import datetime as dt
import inspect
import json
import logging
import os
import sys

# The PEAK bootloader imports agent files as TOP-LEVEL modules (importlib.import_module
# on the file stem), so relative imports fail. Add the package root (python/) to sys.path
# so `commu_opti` is importable regardless of how the file is loaded.
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))

from peak import Agent, CyclicBehaviour, JoinCommunity, Message, getLogger
from commu_opti.community import pyo
from commu_opti.community.member_agent import member as member_model
from commu_opti.commu_builder import define_devices
from commu_opti.generate_device_infos import generate_member_params
from commu_opti.agent.utils import json_loader, restore_tuple_keys


logger = getLogger(__name__)

# Message types handled by the member agent, in priority order.
priority_list = [
    "generic_info",
    "add_to_community",
    "build_members_model",
    "request_ref_values_members",
    "init_member",
    "update_member_model",
    "request_member_optimization",
    "request_power_information",
    "request_obj_information",
]


class agent_house(Agent):
    """Member agent: generates its own device data locally and runs its own
    Pyomo model, orchestrated by the aggregator through the community (MUC) room.

    The member id is derived from the JID localpart (member_3 -> id 3) so that
    all agents agree on member ids without any shared state.
    """

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.community_name = "community"
        self.aggregator_jid = ""
        self.member_id = 0 # Later should be the aggregator that gives id, otherwise it does not make sense
        self.commu = None
        self.member_model = None
        self.member_params = None
        self.socio = [1, 0, 0, 0]
        self.generic_info = None
        # Price options (eco/enviro/auto/confort) received with the generic info.
        self.price_options = {}
        self._behaviour = None

    # ------------------------------------------------------------------ #
    # Low-level message helpers (delegate to the main behaviour)          #
    # ------------------------------------------------------------------ #

    async def send(self, msg: Message) -> None:
        await self._behaviour.send(msg)

    async def receive(self, timeout=None):
        return await self._behaviour.receive(timeout=timeout)

    async def _send_to_aggregator(self, body, type_):
        mes = Message(to=self.aggregator_jid)
        mes.body = json.dumps(body)
        mes.set_metadata("type", type_)
        await self._behaviour.send(mes)

    # ------------------------------------------------------------------ #
    # Message parsing                                                     #
    # ------------------------------------------------------------------ #

    async def parse_message(self, msg):
        sender = str(msg.sender.bare()) if msg.sender else ""
        is_aggregator = sender == self.aggregator_jid
        is_community = sender == f"{self.community_name}@conference.{self.jid.domain}"
        if not (is_aggregator or is_community):
            return None
        logger.debug(f"Member {self.member_id} received message from {sender}: {msg.body}")
        body = json_loader(msg.body)
        if not isinstance(body, dict):
            return None
        logger.debug(f"Json_loaded body: {body}")
        ordered_list = [key for key in priority_list if key in body] + [
            key for key in body if key not in priority_list
        ]
        for key in ordered_list:
            value = body[key]
            if hasattr(self, key):
                logger.debug(f"{key=}, {value=}")
                attr = getattr(self, str(key))
                if inspect.iscoroutinefunction(attr):
                    return await attr(**value)
                return attr(**value)
        return None

    # ------------------------------------------------------------------ #
    # Handlers (called by parse_message)                                  #
    # ------------------------------------------------------------------ #

    def generate_data(self, **kwargs):
        """Receive generic/global info (date, location, weather, prices,
        community params) and generate this member's own device data locally."""
        self.generic_info = kwargs
        community_params = kwargs.get("community_params", {})
        socios = community_params.get("socios", [])
        if self.member_id < len(socios):
            self.socio = socios[self.member_id]

        # The date arrives as an ISO string — parse it back to a datetime.
        date = kwargs.get("date")
        if isinstance(date, str):
            date = dt.datetime.fromisoformat(date)

        # n_members is a community-level parameter; each member generates its
        # own data with n_members=1.
        member_params_kwargs = {k: v for k, v in community_params.items() if k != "n_members"}
        params, date, weather, price_options = generate_member_params(
            n_members=1,
            date=date,
            location=kwargs.get("location"),
            **member_params_kwargs,
        )
        self.member_params = params[0]
        self.member_params["parameters"]["socio"] = self.socio
        self.member_params["parameters"]["id_"] = self.member_id
        # Store the price options so they can be merged into the build kwargs
        # (eco/enviro/auto/confort) when building the model.
        self.price_options = kwargs.get("price_options", {}) or price_options

        # Build the model right away: the aggregator triggers calc_ref_values
        # (request_ref_values_members) BEFORE build_members_model, so the model
        # must already exist here.
        self.build_members_model()
        logger.info(f"Member {self.member_id} generated its device data")

    def add_to_community(self, commu, member_id):
        self.commu = commu
        if isinstance(member_id, int):
            self.member_id = member_id
        if self.member_model is not None:
            self.member_model.add_to_community(commu, self.member_id)
    
    def build_members_model(self, **kwargs):
        """Build the member Pyomo model from locally generated params."""
        if self.member_params is None:
            logger.warning(f"Member {self.member_id} has no params yet (generic_info not received)")
            return
        param = self.member_params
        devices = define_devices(param["devices"], **param["device_options"])

        build_kwargs = {**param["parameters"], **kwargs}
        build_kwargs["method"] = "centralized"  # do not auto-build in the constructor
        build_kwargs["id_"] = self.member_id
        build_kwargs["socio"] = self.socio
        # Merge the price options (eco/enviro/auto/confort) into the build kwargs.
        build_kwargs.update(self.price_options)

        self.member_model = member_model(devices=devices, **build_kwargs)
        if self.commu is not None:
            self.member_model.add_to_community(self.commu, self.member_id)
        # Rebuild with the community set so P_sent is not fixed to 0.
        self.member_model.build_model(**build_kwargs)
        logger.info(f"Member {self.member_id} built its model")

    async def request_ref_values_members(self, **kwargs):
        # Safety: the model should already exist (built in generic_info), but
        # build it if not.
        if self.member_model is None:
            self.build_members_model()
        # Merge the price options into the kwargs so the reference model uses
        # the community prices (eco/enviro/auto/confort).
        ref_kwargs = {**kwargs, **self.price_options}
        self.member_model.calc_ref_values(**ref_kwargs)
        # calc_ref_values clears the model and restores commu (self.commu =
        # self.full_commu); rebuild it for the ADMM iterations.
        logger.info(f"Member {self.member_id} calculated reference values, {self.member_model.ref_values=}")
        ref_values = self.member_model.ref_values
        # Make an aggregated references for avoiding 0 values and having the same reference as centralized model
        await self._send_to_aggregator(ref_values, "ref_values")
        logger.debug(f"Member {self.member_id} sent reference values to aggregator: {ref_values}")
        new_ref_values = None
        while True:
            # Wait for the aggregator to send new reference values (if any).
            agg_answer = await self.receive(timeout=1)
            if agg_answer is None:
                continue
            body = json_loader(agg_answer.body)
            if isinstance(body, dict) and body.get("ref_values") : 
                new_ref_values = body["ref_values"]
                logger.info(f"Member {self.member_id} received new reference values from aggregator: {new_ref_values}")
                self.member_model.ref_values = new_ref_values
                break
        if new_ref_values is not None:
            logger.debug(f"Member {self.member_id} updating reference values: {new_ref_values}")
            self.member_model.ref_values = new_ref_values
        self.member_model.build_model(**ref_kwargs)
        
        

    def init_member(self, x_0, Surplus):
        # x_0/Surplus arrive as {"i,t": value} (JSON string keys) — restore tuples.
        x_0 = restore_tuple_keys(x_0)
        Surplus = restore_tuple_keys(Surplus)
        rec_0 = {t: x_0[self.member_id, t] for t in self.member_model.time_index}
        sent_0 = {t: Surplus[self.member_id, t] for t in self.member_model.time_index}
        self.member_model.init_values(rec_0=rec_0, sent_0=sent_0)

    def update_member_model(self, **kwargs):
        self.member_model.update_model_admm(custom_active_id=kwargs.get("custom_active_id"))
        # Convert pyo Params to plain dicts for store_values.
        admm_kwargs = {}
        for key in ("rho", "z_k", "u_k", "z2_k", "u2_k"):
            val = kwargs.get(key)
            if val is None:
                continue
            if hasattr(val, "extract_values"):
                val = val.extract_values()
            # z_k/u_k arrive as {"i,t": value} (JSON string keys) — restore tuples.
            val = restore_tuple_keys(val)
            admm_kwargs[key] = val
        if kwargs.get("active_members") is not None:
            admm_kwargs["active_members"] = kwargs["active_members"]
        self.member_model.update_params_admm(**admm_kwargs)

    async def request_member_optimization(self, solver, solver_options):
        self.member_model.self_optimize(solver, options=solver_options)
        rec = self.member_model.mod_member.P_rec.extract_values()
        sent = self.member_model.mod_member.P_sent.extract_values()
        obj = pyo.value(self.member_model.mod_member.obj_expr)
        pena = pyo.value(
            self.member_model.mod_member.rho / 2 * self.member_model.mod_member.sqr_pena_expr
        )
        await self._send_to_aggregator(
            {"rec": rec, "sent": sent, "obj": obj, "pena": pena}, "optimization_result"
        )

    async def request_power_information(self, privacy=0, from_memory=False):
        powers = self.member_model.send_power_information(privacy=privacy, from_memory=from_memory)
        await self._send_to_aggregator(powers, "power_information")

    async def request_obj_information(self, from_memory=False):
        objs = self.member_model.send_obj_information(from_memory=from_memory)
        await self._send_to_aggregator(objs, "obj_information")

    # ------------------------------------------------------------------ #
    # Main behaviour                                                      #
    # ------------------------------------------------------------------ #

    class MemberBehaviour(CyclicBehaviour):
        async def on_start(self):
            self.agent._behaviour = self
            self.agent.aggregator_jid = f"aggregator@{self.agent.jid.domain}"
            await self.wait_for(
                JoinCommunity(
                    self.agent.community_name,
                    f"conference.{self.agent.jid.domain}",
                )
            )
            logger.info(f"Member {self.agent.member_id} joined community")
            # Register to the aggregator (direct message).
            mes = Message(to=self.agent.aggregator_jid)
            mes.body = json.dumps({"register": {"member_id": self.agent.member_id}})
            await self.send(mes)
            logger.info(f"Member {self.agent.member_id} registered")

        async def run(self):
            msg = await self.receive(timeout=1)
            if not msg or not msg.body:
                return
            await self.agent.parse_message(msg)

    async def setup(self):
        # Derive the member id from the JID localpart: member_3 -> 3
        localpart = self.jid.localpart
        if localpart.startswith("member_"):
            try:
                self.member_id = int(localpart.split("_")[1])
            except ValueError:
                logger.warning(f"Could not parse member id from localpart {localpart}")
        self.add_behaviour(self.MemberBehaviour())
