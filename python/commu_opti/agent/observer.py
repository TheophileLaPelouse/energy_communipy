import asyncio
import datetime as dt
import json
import logging
import os
import sys

# The PEAK bootloader imports agent files as TOP-LEVEL modules (importlib.import_module
# on the file stem), so relative imports fail. Add the package root (python/) to sys.path
# so `commu_opti` is importable regardless of how the file is loaded.
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))

from peak import Agent, CyclicBehaviour, Message

from commu_opti.generate_device_infos import generate_member_params
from commu_opti.plotting.plot_functions import plot_power_curves
from commu_opti.agent.utils import json_loader, json_safe


logger = logging.getLogger(__name__)


class observer(Agent):
    """Observer agent: controller of the simulation, OUTSIDE the community.

    The observer sends generic/global information (date, location, weather,
    prices, community params) to the aggregator via a direct message, then
    waits for the optimization results and plots them.
    """

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.aggregator_jid = ""
        self._behaviour = None

    # ------------------------------------------------------------------ #
    # Low-level message helpers (delegate to the main behaviour)          #
    # ------------------------------------------------------------------ #

    async def send(self, msg: Message) -> None:
        await self._behaviour.send(msg)

    async def receive(self, timeout=None):
        return await self._behaviour.receive(timeout=timeout)

    def _new_message(self, to: str, body: dict, type_: str = None) -> Message:
        mes = Message(to=to)
        mes.body = json.dumps(body)
        if type_ is not None:
            mes.set_metadata("type", type_)
        return mes

    # ------------------------------------------------------------------ #
    # Simulation orchestration                                            #
    # ------------------------------------------------------------------ #

    def build_generic_info(self) -> dict:
        """Build the generic/global info sent to the aggregator.

        The date and location are chosen here (deterministic for reproducibility
        or random) and shared with all members so they derive consistent data.
        """
        # Deterministic date/location for reproducibility (can be overridden).
        date = dt.datetime(2025, 3, 15)
        location = (45.76, 4.83)  # Lyon

        n_members = 3
        nb_of_days = 1
        deltat = 1
        horizon = 24
        total_time = (horizon * nb_of_days) // deltat

        # Generate the community params (weather, prices, member params).
        params, date, weather, price_options = generate_member_params(
            n_members=n_members,
            nb_of_days=nb_of_days,
            deltat=deltat,
            horizon=horizon,
            date=date,
            location=location,
        ) # Un peut overkill
        socios = [param["parameters"]["socio"] for param in params]

        community_params = {
            "n_members": n_members,
            "nb_of_days": nb_of_days,
            "deltat": deltat,
            "horizon": horizon,
            "total_time": total_time,
            "socios": socios,
            "method": "admm",
            "solving_method": "admm",
            "calc_ref": True,
            "rho": 1e-8,
            "power_max_random": 1000,
            "eps_r": 1e-2,
            "eps_s": 1e-2,
            "max_iter": 100,
            "solver": "gurobi",
            "solver_options": {"MIPGap": 1e-6, "FeasibilityTol": 1e-6, "OptimalityTol": 1e-6},
            "bat_exchange": True,
        }

        generic_info = {
            "date": date.isoformat(),
            "location": list(location),
            "weather": weather,
            "price_options": price_options,
            "community_params": community_params,
        }
        return generic_info

    def plot_results(self, results: dict) -> None:
        """Plot the aggregated power curves from the optimization results."""
        aggregated_powers = results.get("aggregated_powers", {})
        powers = {k: v for k, v in aggregated_powers.items() if k != "devices"}
        total_time = self.generic_info["community_params"]["total_time"]
        deltat = self.generic_info["community_params"]["deltat"]
        plot_power_curves(
            total_time=total_time,
            deltat=deltat,
            powers=powers,
            title="Aggregated community powers (ADMM)",
            xlabel="Time (h)",
            ylabel="Power (W)",
        )

    # ------------------------------------------------------------------ #
    # Main behaviour                                                      #
    # ------------------------------------------------------------------ #

    class ObserverBehaviour(CyclicBehaviour):
        """Main behaviour: sends generic info, waits for results, plots, stops."""

        async def on_start(self):
            self.agent._behaviour = self
            self.agent.aggregator_jid = f"aggregator@{self.agent.jid.domain}"
            # Wait a bit for the aggregator to be ready.
            print("BONJOUR2")
            await asyncio.sleep(2)
            generic_info = self.agent.build_generic_info()
            self.agent.generic_info = generic_info
            mes = self.agent._new_message(
                self.agent.aggregator_jid,
                {"generic_info": json_safe(generic_info)},
                type_="generic_info",
            )
            await self.send(mes)
            logger.info("Observer sent generic_info to aggregator")

        async def run(self):
            msg = await self.receive(timeout=1)
            if not msg:
                return
            body = json_loader(msg.body)
            if not isinstance(body, dict):
                return
            if "results" in body:
                results = body["results"]
                logger.info("Observer received optimization results")
                self.agent.plot_results(results)
                await self.agent.stop()
            elif "error" in body:
                logger.error(f"Observer received error: {body['error']}")
                await self.agent.stop()

    async def setup(self):
        print("BONJOUR")
        self.add_behaviour(self.ObserverBehaviour())
