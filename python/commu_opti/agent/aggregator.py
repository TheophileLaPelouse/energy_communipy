import asyncio
import json
import logging
import os
import sys
import time
from typing import Any, Dict, List, Optional

# The PEAK bootloader imports agent files as TOP-LEVEL modules (importlib.import_module
# on the file stem), so relative imports fail. Add the package root (python/) to sys.path
# so `commu_opti` is importable regardless of how the file is loaded.
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))

from peak import Agent, CyclicBehaviour, JoinCommunity, Message, getLogger
from commu_opti.community.community_agent import community
from commu_opti.agent.utils import json_loader, json_safe


logger = getLogger(__name__)


class aggregator(Agent):
    """Aggregator agent: orchestrates member agents in a community (ADMM path).

    The aggregator is the controller of the community. It receives generic/global
    information (date, location, weather, prices, community params) from an
    observer agent (outside the community) and orchestrates the member agents
    through the community (MUC) room.

    All message I/O goes through the single main behaviour (`Listener`) which owns
    the message queue — SPADE/PEAK agents have no `send`/`receive` themselves.
    """

    def __init__(self, *args, **kwargs):
        self.community_name = kwargs.pop("community_name", "community")
        super().__init__(*args, **kwargs)
        self.community = None
        self.community_jid = ""
        # jid (bare, str) -> member_id
        self.members_jid: Dict[str, int] = {}
        # member_id -> member localpart (nickname in the MUC room)
        self.members_localpart: Dict[int, str] = {}
        # member_id -> power information dict (filled by receive_member_information)
        self.members_power: Dict[int, Dict] = {}
        # member_id -> objective information dict (filled by receive_member_information)
        self.members_obj: Dict[int, Dict] = {}
        # The main behaviour owning the message queue
        self._behaviour: Optional["aggregator.Listener"] = None
        # Generic/global info received from the observer
        self.generic_info: Optional[Dict] = None
        # Observer jid (bare) to send results back to
        self.observer_jid: str = ""

    # ------------------------------------------------------------------ #
    # Low-level message helpers (delegate to the main behaviour)          #
    # ------------------------------------------------------------------ #

    async def send(self, msg: Message) -> None:
        """Send a direct message (delegates to the main behaviour)."""
        await self._behaviour.send(msg)

    async def send_to_community(self, msg: Message) -> None:
        """Send a message to the community room (delegates to the main behaviour)."""
        await self._behaviour.send_to_community(msg)

    async def receive(self, timeout: Optional[float] = None) -> Optional[Message]:
        """Receive a message (delegates to the main behaviour)."""
        return await self._behaviour.receive(timeout=timeout)

    # ------------------------------------------------------------------ #
    # Message construction helpers                                        #
    # ------------------------------------------------------------------ #

    def _new_message(self, to: str, body: Dict, type_: Optional[str] = None) -> Message:
        mes = Message(to=to, sender=self.jid)
        mes.body = json.dumps(body)
        if type_ is not None:
            mes.set_metadata("type", type_)
        return mes

    def _community_message(self, body: Dict, type_: Optional[str] = None) -> Message:
        return self._new_message(self.community_jid, body, type_)

    # ------------------------------------------------------------------ #
    # logger thing                                                 #
    # ------------------------------------------------------------------ #
    
    def _log(self, infos, warnings, errors) :
        for info in infos : 
            logger.info(info)
        for warning in warnings : 
            logger.warning(warning)
        for error in errors : 
            logger.error(error)
    
    # ------------------------------------------------------------------ #
    # Member registration                                                 #
    # ------------------------------------------------------------------ #

    def register_member(self, sender_jid: str, member_id: int) -> None:
        """Register a member (by its bare JID) with its member id."""
        self.members_jid[sender_jid] = member_id
        self.members_localpart[member_id] = sender_jid.split("@")[0]
        logger.info(f"Registered member {member_id} (jid {sender_jid})")

    def _sender_key(self, msg: Message) -> str:
        """Normalize a message sender to a bare JID string.

        Community (MUC) messages have sender = room@conference.domain/nickname,
        so we match by the resource (nickname = member localpart). Direct messages
        have sender = bare JID.
        """
        if msg.sender is None:
            return ""
        # if msg.sender.resource:
        #     return msg.sender.resource
        return str(msg.sender.bare())

    # ------------------------------------------------------------------ #
    # Receiving member messages (direct or via community)                 #
    # ------------------------------------------------------------------ #

    async def receive_member_messages(self, type_: str, timeout: float = 10) -> Dict[int, str]:
        """Receive messages of a given type from all registered members.

        Returns a dict {member_id: body} (bodies are JSON strings).
        """
        messages: Dict[int, str] = {}
        while len(messages) < len(self.members_jid):
            msg = await self.receive(timeout=timeout)
            if not msg:
                break
            if msg.get_metadata("type") != type_:
                continue
            key = self._sender_key(msg)
            member_id = self.members_jid.get(key)
            if member_id is None:
                logger.warning(f"Message from unknown member: {key}, possible keys: {list(self.members_jid.keys())}")
                continue
            logger.debug(f"Message from member: {key}")
            messages[member_id] = msg.body
        return messages

    async def receive_member_information(self, privacy: int = 0, from_memory: bool = False) -> None:
        """Request and collect power + objective information from all members.

        Fills `self.members_power` and `self.members_obj` (keyed by member_id).
        """
        # Ask members to send their power information
        mes = self._community_message(
            {"request_power_information": {"privacy": privacy, "from_memory": from_memory}},
            type_="request_power_information",
        )
        await self.send_to_community(mes)

        powers = await self.receive_member_messages("power_information", timeout=60)
        self.members_power = {member_id: json_loader(body) for member_id, body in powers.items()}

        # Ask members to send their objective information
        mes = self._community_message(
            {"request_obj_information": {"from_memory": from_memory}},
            type_="request_obj_information",
        )
        await self.send_to_community(mes)

        objs = await self.receive_member_messages("obj_information", timeout=60)
        self.members_obj = {member_id: json_loader(body) for member_id, body in objs.items()}

    # ------------------------------------------------------------------ #
    # ADMM orchestration (called by community_agent.py)                   #
    # ------------------------------------------------------------------ #

    async def add_all_to_community(self, commu, member_id, send_message=False, message_name="") -> None:
        # commu contains a set (member_set) which is not JSON-serializable.
        commu = json_safe(commu)
        mes = self._community_message({"add_to_community": {"commu": commu, "member_id": member_id}})
        await self.send_to_community(mes)

    async def build_members_model(self, message_name, send_message=False, **kwargs) -> None:
        mes = self._community_message({"build_members_model": json_safe(kwargs)})
        await self.send_to_community(mes)

    async def request_ref_values_members(self, **kwargs) -> List[List[float]]:
        mes = self._community_message({"request_ref_values_members": json_safe(kwargs)}, type_="request_ref_values_members")
        await self.send_to_community(mes)

        answers = await self.receive_member_messages("ref_values", timeout=60)
        logger.debug(f"Aggregator received reference values from members: {answers}")
        member_ref_values = {}
        for member_id, body in answers.items():
            member_ref_values[member_id] = json_loader(body)
        return member_ref_values
        

    async def update_members_model(self, message_name="", send_message=False, **kwargs) -> None:
        mes = self._community_message({"update_member_model": json_safe(kwargs)})
        await self.send_to_community(mes)

    async def init_members(self, x_0, Surplus, message_name="", send_message=False) -> None:
        mes = self._community_message(
            {"init_member": {"x_0": json_safe(x_0), "Surplus": json_safe(Surplus)}}
        )
        await self.send_to_community(mes)

    async def request_member_optimization(self, solver, solver_options, message_name="", send_message=False) -> None:
        mes = self._community_message(
            {"request_member_optimization": {"solver": solver, "solver_options": solver_options}},
            type_="request_member_optimization",
        )
        await self.send_to_community(mes)

    async def admm_step(self, member_args, solver, solver_options):
        """One ADMM iteration: update member models, request optimization, collect results.

        Returns (rec, sent, obj, pena) where rec/sent are dicts {member_id: {t: value}}
        and obj/pena are floats (summed over members).
        """
        await self.update_members_model(message_name="admm_step", **member_args, send_message=False)
        await self.request_member_optimization(solver, solver_options, message_name="admm_step", send_message=True)

        results_members = await self.receive_member_messages("optimization_result", timeout=60)

        results = {"rec": {}, "sent": {}, "obj": 0.0, "pena": 0.0}
        for member_id, body in results_members.items():
            result = json_loader(body)
            results["rec"][member_id] = result["rec"]
            results["sent"][member_id] = result["sent"]
            results["obj"] += float(result["obj"])
            results["pena"] += float(result["pena"])
        return results["rec"], results["sent"], results["obj"], results["pena"]

    # ------------------------------------------------------------------ #
    # Orchestration (called by the Listener when generic_info arrives)    #
    # ------------------------------------------------------------------ #

    async def run_community_optimization(self, generic_info: Dict) -> Dict:
        """Build the community object and run the ADMM optimization.

        Returns the results dict (JSON-safe) to send back to the observer.
        """
        community_params = generic_info.get("community_params", {})
        n_members = community_params.get("n_members", len(self.members_jid))
        socios = community_params.get("socios", [])

        # Members are dicts {"socio": [...]} in agent mode (no local models).
        members = [{"socio": socios[i] if i < len(socios) else [1, 0, 0, 0]} for i in range(n_members)]

        # Build the community object and wire it to this aggregator.
        commu = community(members, **community_params)
        commu.agent = self
        self.community = commu

        # Forward the generic info to the members so they can generate their own
        # device data locally (date, location, weather, prices, community params).
        mes = self._community_message(
            {"generate_data": json_safe(generic_info)},
            type_="generic_info",
        )
        await self.send_to_community(mes)

        # Run the ADMM optimization (skip repair_admm_solution — testing-only).
        warnings, infos = await commu.calc_ref_values(**community_params)
        self._log(infos, warnings, [])
        # Send the computed reference values to the members so they can normalize their objectives.
        mes = self._community_message({"ref_values": json_safe(commu.ref_values)}, type_="ref_values")
        await self.send_to_community(mes)
        logger.info("ref values sent to members")
        
        await commu.build_model(**community_params)
        
        await commu.optimize_admm(**community_params)
        
        await commu.aggregate_distributed_information()

        return commu.results

    # ------------------------------------------------------------------ #
    # Main behaviour                                                      #
    # ------------------------------------------------------------------ #

    class Listener(CyclicBehaviour):
        """Main behaviour: joins the community and handles incoming messages."""

        async def on_start(self):
            self.agent._behaviour = self
            self.agent.community_jid = (
                f"{self.agent.community_name}@conference.{self.agent.jid.domain}"
            )
            await self.wait_for(
                JoinCommunity(
                    self.agent.community_name,
                    f"conference.{self.agent.jid.domain}",
                )
            )
            logger.info(f"Aggregator joined community {self.agent.community_jid}")

        async def run(self):
            msg = await self.receive(timeout=1)
            if not msg or not msg.body:
                return
            # Skip our own messages echoed back by the MUC room: the room
            # broadcasts every message to all occupants, including the sender
            # (sender = room@conference.domain/<nickname>, nickname = localpart).
            if msg.sender is not None and msg.sender.resource == self.agent.jid.localpart:
                return

            body = json_loader(msg.body)
            if not isinstance(body, dict):
                return

            # Member registration (direct message)
            if "register" in body:
                sender = str(msg.sender.bare())
                member_id = body["register"].get("member_id")
                if member_id is not None:
                    self.agent.register_member(sender, member_id)
                return

            # Generic info from the observer (direct message) -> run the optimization
            if "generic_info" in body:
                sender = str(msg.sender.bare())
                self.agent.observer_jid = sender
                generic_info = body["generic_info"]
                self.agent.generic_info = generic_info
                logger.info(f"Aggregator received generic_info from observer {sender}")
                try:
                    results = await self.agent.run_community_optimization(generic_info)
                    # Send results back to the observer
                    mes = self.agent._new_message(
                        self.agent.observer_jid,
                        {"results": json_safe(results)},
                        type_="optimization_results",
                    )
                    await self.send(mes)
                    logger.info("Aggregator sent optimization results to observer")
                except Exception as e:
                    logger.exception(f"Community optimization failed: {e}")
                    mes = self.agent._new_message(
                        self.agent.observer_jid,
                        {"error": str(e)},
                        type_="optimization_error",
                    )
                    await self.send(mes)
                return

            # Other messages are handled by the orchestrator (community_agent)
            # via the agent methods; nothing to do here for now.
            logger.info(f"Aggregator received message: {body}")

    async def setup(self):
        self.add_behaviour(self.Listener())
