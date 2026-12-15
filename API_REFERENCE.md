# API & Codebase Reference — PEAK/SPADE agentic simulation (ADMM path)

> Compact reference. Interpreter: `~/Documents/Centrale cours/G3/Projet/project_env/bin/python` (Py3.9). Run from `python/`. Solver: `"gurobi"`. XMPP server must be running (MUC `conference.` component).

## 1. PEAK/SPADE API (verified from site-packages)

### Boot & processes
- `peak start mas.yaml` → **each agent in a SEPARATE process** (multiprocessing). NO shared memory — all coordination via XMPP.
- `peak/bootloader.py::_get_class(file)`: file MUST contain a class **named exactly like the file** (`observer.py` → `class observer`). Agent instantiated as `agent_class(jid, cid, verify_security)` → `__init__(self, jid, cid=0, verify_security=False)`.
- mas.yaml agent entry keys: `file, jid, cid, log_level, log_folder, log_file_mode, verify_security, debug_mode, port`.

### Agent (peak.core.Agent, extends spade Agent)
- `__init__(self, jid, cid=0, verify_security=False)`; `self.jid` = aioxmpp JID; `self.name` = localpart; `self.communities` = dict of MUC Rooms; `self._muc_client`.
- **CRITICAL: Agent has NO `send()`/`receive()`** — only **behaviours** do. Agent-level `self.send(...)`/`self.receive(...)` is broken.
- Message dispatch: `Agent._message_received` → `dispatch(msg)` → enqueues msg to **every behaviour whose `match(msg)` is True** (template match). No match → warning `No behaviour matched for message`.

### Behaviours (peak.core, all mixin `_BehaviourMixin`)
- Classes: `OneShotBehaviour`, `CyclicBehaviour`, `PeriodicBehaviour`, `TimeoutBehaviour`, `FSMBehaviour`, `State`.
- Behaviour methods: `send(msg)`, `receive(timeout=None)` (own asyncio.Queue; None = wait forever), `join_community(jid)`, `leave_community(jid)`, `send_to_community(msg)` (msg.to = room jid), `wait_for(behaviour, template=None)`, `community_members(jid)`, `list_communities(node_jid)`.
- `setup()` on Agent: `self.add_behaviour(BehaviourClass(), template)`.

### Message (peak.message.Message)
- Ctor: `Message(to=None, sender=None, body=None, thread=None, metadata=None)`.
- `to`/`sender`: aioxmpp JID (accepts str). `body`: **MUST be str — setter raises TypeError for non-str** → always `json.dumps(...)`.
- `set_metadata(key, value)` / `get_metadata(key)`; `prepare()` → aioxmpp.Message.

### Template (peak.template.Template)
- `set_metadata(key, value)`; `match(message)` — matches to/sender (domain, localpart, resource), body, thread, metadata. Resource ignored if absent.

### Community behaviours
- `JoinCommunity(path, domain, tags=[])` (OneShotBehaviour): joins `node_down@domain` for each path node, then `nodes[-1]_down@domain` AND `nodes[-1]@domain`. Joining `"community"` joins BOTH `community_down@conference.domain` and `community@conference.domain`.
- `LeaveCommunity(path, domain)`: leaves `nodes[-1]@domain` then `nodes[-1]_down@domain`.

### JID & sender normalization
- aioxmpp JID: `jid.localpart`, `jid.domain`, `jid.resource`, `jid.bare()`.
- **MUC (community) message senders = `room@conference.domain/nickname`** → match member by `msg.sender.resource` (nickname = member localpart).
- **Direct messages: sender = bare JID** → normalize with `str(msg.sender.bare())`.

## 2. Codebase — agent layer

### `python/commu_opti/agent/aggregator.py` (Phase 1 target — REWRITE)
- `class aggregator(Agent)`; `__init__` pops `community_name` (default `"community"`); attrs: `community=None`, `community_jid=""`, `members_jid={}` (jid→member_id), `current_message=None`.
- `community_jid = f"{community_name}@conference.{domain}"`.
- Methods called by `community_agent.py` (ADMM path) — all must work:
  - `add_all_to_community(commu, member_id, send_message=False, message_name="")` → body `{'add_to_community': {'commu': commu, 'member_id': member_id}}` to community.
  - `build_members_model(message_name, send_message=False, **kwargs)` → body `{'build_members_model': kwargs}`.
  - `request_ref_values_members(**kwargs)` → body `{'request_ref_values_members': kwargs}`; receives type `"ref_values"`; returns list of ref values indexed by member_id. **BUG: `for jid, ref_values in answers.items()` shadows the list.**
  - `update_members_model(message_name="", send_message=False, **kwargs)` → body `{"update_member_model": kwargs}`.
  - `init_members(x_0, Surplus, message_name="", send_message=False)` → body `{"init_member": {"x_0": x_0, "Surplus": Surplus}}`.
  - `request_member_optimization(solver, solver_options, message_name="", send_message=False)` → body `{"request_member_optimization": {"solver": solver, "solver_options": solver_options}}`.
  - `admm_step(member_args, solver, solver_options)` → update + request opt + receive type `"optimization_result"`; returns `(rec, sent, obj, pena)` dicts keyed by member_id. **BUG: `results["obj"][id_] += ...` on int (obj/pena are floats).**
- **MISSING (must add):** `receive_member_information(privacy=0, from_memory=False)` filling `self.members_power` (member_id → power dict) and `self.members_obj` (member_id → obj dict).
- Listener behaviour: joins community, sets `community_jid`.

### `python/commu_opti/agent/agent_house.py` (Phase 2 target)
- `class member(Agent)` **SHADOWS** imported `member` model from `..community.member_agent` (bug — `build_member_object` instantiates the Agent, not the model).
- `parse_message(msg)`: dispatch via `priority_list = ["add_to_community", "init_member", "update_member_model", "build_members_model", "request_ref_values_members", "request_member_optimization"]`; checks `hasattr(self, key)`, awaits if coroutine.
- Bugs: `aggregator_jid` never set; hardcoded `"group1"`; `build_member_object` never called; `request_ref_values_members` sends `calc_ref_values()` return (bool) instead of `self.member_model.ref_values`; `request_member_optimization` uses `mod_member.obj_expr()` (should be `pyo.value(...)`).
- MemberBehaviour: CyclicBehaviour joining `"group1"`.

### `python/commu_opti/agent/utils.py`
- `json_loader(json_string)` — accepts dict/list or JSON str; recursively coerces str→int/float/bool; returns None on error.

### `python/commu_opti/agent/__init__.py`
- `from peak import Agent, OneShotBehaviour`.

## 3. Codebase — community layer

### `python/commu_opti/community/community_agent.py` (Phase 4 — small fixes, ADMM only)
- `community.__init__(members, **kwargs)`: members are **dicts with `"socio"`**; calls async `calc_ref_values(**kwargs)` + `build_model(**kwargs)` WITHOUT await → **user approved: make init a pure constructor**; aggregator calls async methods explicitly.
- `build_model(**kwargs)` async (ADMM branch): `await self.agent.add_all_to_community(commu, self.members_id, message_name=...)` → `await self.agent.build_members_model(message_name, send_message=True, **kwargs)` → `self.build_admm(**kwargs)`.
- `calc_ref_values(**kwargs)` async: `await self.agent.request_ref_values_members(self.members_id, **kwargs, from_community=True)`; sums member ref values.
- `optimize_admm(solver, **kwargs)` async: **BUGS — `self.init_admm(...)` (line ~330) and `self.aggregate_distributed_information()` (lines ~481, 491) missing `await`.** Loop: `for_sent_k_1, for_rec_k_1, objs, penas = await self.agent.admm_step(member_args, solver, solver_options)` → `self.optimize(solver, options=solver_options)` → residuals r_k/s_k → update U, z_k/z2_k.
- `aggregate_distributed_information(privacy=0, from_memory=False)` async: `await self.agent.receive_member_information(...)`; reads `self.agent.members_power`/`members_obj` (keyed by member_id); builds `results['aggregated_powers']`, `results['aggregated_objs']`, `results['power_exchange_commu']`.
- `repair_admm_solution(solver, **opts)`: needs LOCAL member objects (`member.admm_repair`) → **DECISION: SKIP for now** (call `optimize_admm` + `aggregate_distributed_information` directly).
- `full_optimization(solver, solving_method_, **kwargs)`: `"admm"` → `optimize_admm` + `repair_admm_solution`.
- `plot_power_curves(**kwargs)` → plotting module.

### `python/commu_opti/community/member_agent.py` (member MODEL — reuse as-is)
- `member.__init__(devices, socio, id_, **kwargs)`: if `method != "centralized"` → `build_model(**kwargs)`; if `calc_ref` → `calc_ref_values` + `build_model`. Attrs: `commu=None`, `full_commu=None`, `ref_values`, `prices_args={}`, `memory={}`.
- `add_to_community(commu, id_)`: sets `commu`, `full_commu`, `id`.
- `build_model(**kwargs)`: full Pyomo model (devices, P_sent/P_self/P_rec, P_grid_plus/minus, price_buy/sell Params from `eco_args["cost_grid_buy"/"cost_grid_sell"]`, obj_expr, build_objective). If `commu is None` → fixes P_sent=0.
- `calc_ref_values(**kwargs)`: commu=None, build, fix devices, solve (`ref_solver="gurobi"`), `ref_values = [price, enviro, auto, confort]`, restore commu. Returns bool flag.
- `send_power_information(privacy=0, until=None, from_memory=False)` → dict `{P_cons, P_prod, P_bat, P_rec, P_sent, P_self, P_grid, P_grid_plus, P_grid_minus, devices}` (lists of `pyo.value`).
- `send_obj_information(keys_not_to_send=None, from_memory=False)` → dict `{Objective, price, price_operation, price_invest, enviro, auto, comfort, comfort_flex, comfort_white_goods, comfort_EV}`.
- `update_model_admm(custom_active_id=None)`; `init_values(**kwargs)` (sets P_rec/P_sent/P_self); `update_params_admm(**kwargs)` (rho, z_k, u_k, z2_k, u2_k); `admm_repair(P_rec, P_sent, solver, **opts)`; `self_optimize(solver, options=...)`.

### `python/commu_opti/commu_builder.py`
- `define_devices(list_args, **kwargs)` — needs `args["parameters"]["name"]`; dispatches by `args["type"]` (white_good/flex/EV/fixed/device/AoN/PV/battery/water_heater).
- `define_members(list_args, **kwargs)` → `member(devices=devices, **args["parameters"], **kwargs)`.

### `python/commu_opti/generate_device_infos.py` (reuse as-is)
- `generate_member_params(**kwargs)` → `(params, date, weather, price_options)`; `params` = list of member dicts: `{"devices": {...}, "device_options": {"total_time", "deltat"}, "parameters": {"socio", "calc_ref", "id_", "debug_ref", "building", "nb_people", "presence_profile", "bat_exchange", "time_window", "horizon", "devices_futur"}}`. Member-specific allocation (EV/PV/battery/socio) uses np.random; **weather/prices deterministic from (date, location)**.
- `generate_devices_data(**kwargs)` → `(nb_people, deltat, equipments, build, weather)` — needs date, nb_of_days, location.
- `price_options`: `{"eco": {"cost_grid_buy": prices, "cost_grid_sell": ..., "cost_ex": 0, "cost_PV": 800, "PV_min": 0, "cost_bat": 0.5, "bat_min": 0}, "enviro": {"carbone_grid": 0.5, "carbone_commu": 0.1}, "auto": {"coef_auto": 1}, "pena": {"coef_pena": 1}, "confort": {"coef_p": 10e-5, "coef_t": 1, "coef_c": 10e-3}}`.

## 4. Design decisions (agreed)
1. **Observer = controller OUTSIDE community**; sends generic info (date, location, weather, prices, community params) + commands via **DIRECT messages** to aggregator.
2. **Members generate their OWN device data locally** via `generate_member_params` (adapted, n_members=1) from the generic info.
3. **ADMM only** — do NOT touch centralized branch of `community_agent.py`.
4. **Skip `repair_admm_solution`** for now → aggregator calls `optimize_admm` + `aggregate_distributed_information` directly.
5. **Direct-message registration** (members register with aggregator via direct messages).
6. **Member IDs = JID localpart**.
7. `community.__init__` → pure constructor (no auto async calls).

## 5. Message flow (ADMM)
```
members boot → join community → register with aggregator (direct msg)
observer → aggregator (direct): setup {date, location, community params}
aggregator → community: add_to_community, build_members_model
aggregator → community: request_ref_values_members → members reply type="ref_values"
aggregator → community: init_members (x_0, Surplus)
loop: aggregator → community: update_member_model + request_member_optimization
      → members reply type="optimization_result" {rec, sent, obj, pena}
aggregator: receive_member_information → members_power / members_obj
```
