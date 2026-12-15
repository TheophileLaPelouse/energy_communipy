# API & Codebase Reference — PEAK/SPADE agentic simulation (ADMM path)

> Compact reference. Interpreter: `~/Documents/Centrale cours/G3/Projet/project_env/bin/python` (Py3.9) — **must be quoted in terminal commands** (space in path). Run from `python/`. Solver: `"gurobi"`. XMPP server must be running (MUC `conference.` component). matplotlib warning "Unable to import Axes3D" on import is harmless.

## 1. PEAK/SPADE API (verified from site-packages)

### Boot & processes
- `peak start mas.yaml` → **each agent in a SEPARATE process** (multiprocessing). NO shared memory — all coordination via XMPP.
- `peak/bootloader.py::_get_class(file)` (line 106): file MUST contain a class **named exactly like the file** (`observer.py` → `class observer`, `agent_house.py` → `class agent_house`). `sys.path.append(module_path)` (line 125) → agent files must be in the same dir as mas.yaml (or importable).
- Agent instantiated as `agent_class(jid, cid, verify_security)` → `__init__(self, jid, cid=0, verify_security=False)`.
- **mas.yaml parser** (`peak/cli/start.py::execute_config_file`): `defaults = {file, domain, resource, ssl, log_level, log_folder, log_file_mode, debug_mode, port, clones, verify_security}`; `yaml.full_load`; **`sys.path.append(file.parent)`** (the yaml's parent dir, NOT cwd); per-agent `defaults | agent_args` (agent overrides); requires `file` + `domain`; kwargs built as `{file: file.parent.joinpath(file), jid: JID(agent_name, domain, resource), cid: 0, log_level: upper(), log_folder: file.parent.joinpath(log_folder), log_file_mode, verify_security: agent_args["ssl"], debug_mode, port}`; `clones > 1` → agents named `{name}{cid}`. **NOTE: the yaml key is `ssl` (mapped to the `verify_security` kwarg) — a `verify_security` key in yaml is IGNORED.** Extra keys are IGNORED — cannot pass `n_members` etc. via mas.yaml directly.
- **Bootloader imports agent files as TOP-LEVEL modules** (`importlib.import_module(file_stem)`) → **relative imports (`from ..community...`) FAIL** → agent files use absolute `commu_opti.*` imports + a sys.path bootstrap adding `python/` (see §2).
- `boot_agent` also accepts `single_agent` flag; `port` is applied via `_change_discover_connectors_port` (aioxmpp connector port override).

### Agent (peak.core.Agent, extends spade Agent)
- `__init__(self, jid, cid=0, verify_security=False)`; `self.jid` = aioxmpp JID; `self.name` = localpart; `self.communities` = dict of MUC Rooms; `self._muc_client`.
- **CRITICAL: Agent has NO `send()`/`receive()`** — only **behaviours** do. Agent-level `self.send(...)`/`self.receive(...)` is broken. Our agents delegate via `self._behaviour` (set in behaviour `on_start`).
- `_hook_plugin_after_connection`: `self.presence.approve_all = True`; summons `_muc_client` (aioxmpp.MUCClient) and `_disco`; registers `_message_received` callback for BOTH `MessageType.GROUPCHAT` and `MessageType.NORMAL`.
- Message dispatch: `Agent._message_received(msg)` → `Message.from_node(msg)` → `dispatch(msg)` → enqueues msg to **every behaviour whose `match(msg)` is True**. No match → warning `No behaviour matched for message`.
- `Behaviour.match(message)`: if `self.template` set → `template.match(message)`; **else returns True (matches ALL messages)**.

### Behaviours (peak.core, all mixin `_BehaviourMixin`)
- Classes: `OneShotBehaviour`, `CyclicBehaviour`, `PeriodicBehaviour`, `TimeoutBehaviour`, `FSMBehaviour`, `State`.
- Behaviour methods: `send(msg)`, `receive(timeout=None)` (own asyncio.Queue; None = wait forever; **returns None on TimeoutError**), `join_community(jid)`, `leave_community(jid)`, `send_to_community(msg)` (msg.to = room jid), `wait_for(behaviour, template=None)`, `community_members(jid)`, `list_communities(node_jid)`.
- `setup()` on Agent: `self.add_behaviour(BehaviourClass(), template)`.
- **Verified internals:**
  - `receive(timeout)`: `coro = self.queue.get(); msg = await asyncio.wait_for(coro, timeout=timeout)` → None on timeout.
  - `send_to_community(msg)`: `raw_msg = msg.prepare()`; `group = str(msg.to)`; tries `await self.agent.communities[group].send_message(raw_msg)`; **on exception auto-joins** (`await self.join_community(group)`), sends, then leaves.
  - `join_community(jid)`: `room, _ = self.agent._muc_client.join(_aioxmpp.JID.fromstr(jid), self.agent.name)`; `await first_signal(room.on_enter, room.on_failure)`; stores in `self.agent.communities[jid]`.

### Message (peak.message.Message)
- Ctor: `Message(to=None, sender=None, body=None, thread=None, metadata=None)`.
- `to`/`sender`: aioxmpp JID (accepts str). `body`: **MUST be str — setter raises TypeError for non-str** → always `json.dumps(...)`.
- `set_metadata(key, value)` / `get_metadata(key)`; `prepare()` → aioxmpp.Message.

### Template (peak.template.Template)
- `set_metadata(key, value)`; `match(message)` — matches to/sender (domain, localpart, resource), body, thread, metadata. Resource ignored if absent.

### Community behaviours
- `JoinCommunity(path, domain, tags=[])` (OneShotBehaviour): sends DF message with metadata resource="treehierarchy", path, domain, tags; joins `node_down@domain` for each path node, then `nodes[-1]_down@domain` AND `nodes[-1]@domain`. Joining `"community"` joins BOTH `community_down@conference.domain` and `community@conference.domain`.
- `LeaveCommunity(path, domain)`: leaves `nodes[-1]@domain` then `nodes[-1]_down@domain`.

### JID & sender normalization
- aioxmpp JID: `jid.localpart`, `jid.domain`, `jid.resource`, `jid.bare()`.
- **MUC (community) message senders = `room@conference.domain/nickname`** → match member by `msg.sender.resource` (nickname = member localpart).
- **Direct messages: sender = bare JID** → normalize with `str(msg.sender.bare())`.

## 2. Codebase — agent layer

### `python/commu_opti/agent/aggregator.py` (Phase 1 — REWRITE, committed 235962d)
- **Imports (FIXED for bootloader)**: `sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))` bootstrap (adds `python/`), then absolute `from commu_opti.community.community_agent import community` + `from commu_opti.agent.utils import json_loader, json_safe`. Required because the bootloader imports agent files as top-level modules.
- `class aggregator(Agent)`; `__init__` pops `community_name` (default `"community"`); attrs: `community=None`, `community_jid=""`, `members_jid={}` (jid→member_id), `members_localpart={}` (member_id→localpart), `members_power={}`, `members_obj={}`, `_behaviour=None`, `generic_info=None`, `observer_jid=""`.
- `send(msg)`/`receive(timeout)`/`send_to_community(msg)` delegate to `self._behaviour`.
- `_new_message(to, body, type_)`: `mes.body = json.dumps(body)`; optional `set_metadata("type", type_)`. `_community_message(body, type_)` → to `self.community_jid`.
- `register_member(sender_jid, member_id)`: fills `members_jid` + `members_localpart`.
- `_sender_key(msg)`: if `msg.sender.resource` → resource (MUC nickname); else `str(msg.sender.bare())`.
- `receive_member_messages(type_, timeout=10)`: loops until `len(messages) < len(self.members_jid)`; `msg = await self.receive(timeout=timeout)`; filters by `msg.get_metadata("type") == type_`; maps via `_sender_key` → `members_jid`; returns `{member_id: body}`.
- `receive_member_information(privacy=0, from_memory=False)`: sends `request_power_information` to community, collects `"power_information"` → `self.members_power`; sends `request_obj_information`, collects `"obj_information"` → `self.members_obj`.
- `add_all_to_community(commu, member_id, send_message=False, message_name="")`: `commu = json_safe(commu)` (converts member_set set→list); **ALWAYS sends** `{"add_to_community": {"commu": commu, "member_id": member_id}}`.
- `build_members_model(message_name, send_message=False, **kwargs)`: `json_safe(kwargs)`; **always sends** `{"build_members_model": ...}`.
- `request_ref_values_members(**kwargs)`: sends `{"request_ref_values_members": json_safe(kwargs)}` type_="request_ref_values_members"; collects `"ref_values"` responses; returns `List[List[float]]` keyed by member_id. **FIXED: no more `ref_values` shadowing bug.**
- `update_members_model(message_name="", send_message=False, **kwargs)`: `json_safe(kwargs)`; **always sends** `{"update_member_model": ...}`.
- `init_members(x_0, Surplus, message_name="", send_message=False)`: `json_safe(x_0)`, `json_safe(Surplus)`; **always sends** `{"init_member": {"x_0": ..., "Surplus": ...}}`.
- `request_member_optimization(solver, solver_options, message_name="", send_message=False)`: **always sends** `{"request_member_optimization": {"solver": solver, "solver_options": solver_options}}` type_="request_member_optimization".
- `admm_step(member_args, solver, solver_options)`: `await self.update_members_model(message_name="admm_step", **member_args, send_message=False)`; `await self.request_member_optimization(solver, solver_options, message_name="admm_step", send_message=True)`; `results_members = await self.receive_member_messages("optimization_result", timeout=60)`; returns `(rec, sent, obj, pena)` where rec/sent are `{member_id: {t: value}}` and obj/pena are floats (summed). **FIXED: obj/pena accumulated as floats.**
- `run_community_optimization(generic_info)` async: builds `members = [{"socio": socios[i] if i < len(socios) else [1, 0, 0, 0]} for i in range(n_members)]`; `commu = community(members, **community_params)`; `commu.agent = self`; `self.community = commu`; **forwards `{"generic_info": json_safe(generic_info)}` type_="generic_info" to the community room** (so members generate their device data); `await commu.calc_ref_values(**community_params)`; `await commu.build_model(**community_params)`; `await commu.optimize_admm(solver, **community_params)`; `await commu.aggregate_distributed_information()`; returns `commu.results`.
- `Listener(CyclicBehaviour)`: `on_start` sets `_behaviour`, `community_jid = f"{community_name}@conference.{domain}"`, `await self.wait_for(JoinCommunity(community_name, f"conference.{domain}"))`. `run`: receives (timeout=1); **skips own echoed MUC messages** (`msg.sender.resource == self.agent.jid.localpart` — the room broadcasts to all occupants incl. sender); handles `"register"` (direct msg → `register_member(str(msg.sender.bare()), member_id)`); handles `"generic_info"` (sets observer_jid, generic_info, calls `run_community_optimization`, sends `{"results": json_safe(results)}` type_="optimization_results" back to observer; on exception sends `{"error": str(e)}` type_="optimization_error").

### `python/commu_opti/agent/agent_house.py` (Phase 2 — REWRITE)
- `class agent_house(Agent)` (NOT `member` — avoids shadowing the imported model); imports `member as member_model` from `commu_opti.community.member_agent`.
- **Imports (FIXED for bootloader)**: sys.path bootstrap (adds `python/`), then absolute `from commu_opti.community import pyo`, `from commu_opti.community.member_agent import member as member_model`, `from commu_opti.commu_builder import define_devices`, `from commu_opti.generate_device_infos import generate_member_params`, `from commu_opti.agent.utils import json_loader, restore_tuple_keys`.
- `priority_list = ["generic_info", "add_to_community", "build_members_model", "request_ref_values_members", "init_member", "update_member_model", "request_member_optimization", "request_power_information", "request_obj_information"]`.
- `__init__`: `community_name = "community"`, `aggregator_jid = ""`, `member_id = 0`, `commu = None`, `member_model = None`, `member_params = None`, `socio = [1, 0, 0, 0]`, `generic_info = None`, `price_options = {}` (FIXED — stored from generic_info), `_behaviour = None`.
- `parse_message(msg)`: checks sender is aggregator (`str(msg.sender.bare()) == self.aggregator_jid`) or community (`f"{self.community_name}@conference.{self.jid.domain}"`); `json_loader(msg.body)`; dispatches via priority_list ordering; awaits if coroutine.
- `generic_info(**kwargs)`: stores kwargs; sets `self.socio = socios[self.member_id]`; **parses `date` with `dt.datetime.fromisoformat` if str** (FIXED); **strips `n_members` from community_params** (FIXED — avoids TypeError with `n_members=1`); calls `generate_member_params(n_members=1, date=date, location=kwargs.get("location"), **member_params_kwargs)`; stores `self.member_params = params[0]`; sets socio/id_; **stores `self.price_options = kwargs.get("price_options", {}) or price_options`** (FIXED); **calls `self.build_members_model()` immediately** (FIXED — the aggregator triggers `request_ref_values_members` BEFORE `build_members_model`, so the model must exist already).
- `add_to_community(commu, member_id)`: stores commu, sets member_id, calls `member_model.add_to_community(commu, self.member_id)`.
- `build_members_model(**kwargs)`: `define_devices(param["devices"], **param["device_options"])`; `build_kwargs = {**param["parameters"], **kwargs}`; `build_kwargs["method"] = "centralized"` (avoid auto-build); `build_kwargs["id_"] = self.member_id`; `build_kwargs["socio"] = self.socio`; **`build_kwargs.update(self.price_options)`** (FIXED — merges eco/enviro/auto/confort); `member_model(devices=devices, **build_kwargs)`; `add_to_community` if commu set; `build_model(**build_kwargs)`.
- `request_ref_values_members(**kwargs)`: **builds model if None (safety)**; **`ref_kwargs = {**kwargs, **self.price_options}`** (FIXED — merges price options); `self.member_model.calc_ref_values(**ref_kwargs)`; `self.member_model.build_model(**ref_kwargs)` (calc_ref clears the model — must rebuild); sends `self.member_model.ref_values` type_="ref_values".
- `init_member(x_0, Surplus)`: `restore_tuple_keys` on both; `rec_0 = {t: x_0[self.member_id, t] for t in self.member_model.time_index}`; `sent_0 = {t: Surplus[self.member_id, t]...}`; `init_values(rec_0=rec_0, sent_0=sent_0)`.
- `update_member_model(**kwargs)`: `update_model_admm(custom_active_id=...)`; for ("rho", "z_k", "u_k", "z2_k", "u2_k"): extract_values if pyo, `restore_tuple_keys`, then `update_params_admm(**admm_kwargs)`.
- `request_member_optimization(solver, solver_options)`: `self_optimize(solver, options=solver_options)`; `rec = P_rec.extract_values()`; `sent = P_sent.extract_values()`; `obj = pyo.value(obj_expr)`; `pena = pyo.value(rho/2 * sqr_pena_expr)`; sends `{"rec": rec, "sent": sent, "obj": obj, "pena": pena}` type_="optimization_result".
- `request_power_information(privacy=0, from_memory=False)`: sends `send_power_information(...)` type_="power_information".
- `request_obj_information(from_memory=False)`: sends `send_obj_information(...)` type_="obj_information".
- `MemberBehaviour(CyclicBehaviour)`: `on_start` sets `_behaviour`, `aggregator_jid = f"aggregator@{self.agent.jid.domain}"`, `await self.wait_for(JoinCommunity(self.agent.community_name, f"conference.{self.agent.jid.domain}"))`, sends `{"register": {"member_id": self.agent.member_id}}` direct to aggregator. `run`: `receive(timeout=1)` → `parse_message(msg)`.
- `setup()`: derives member_id from JID localpart (`member_3` → 3); adds MemberBehaviour.

### `python/commu_opti/agent/observer.py` (Phase 3 — NEW FILE)
- `class observer(Agent)`; `__init__` sets `aggregator_jid = ""`, `_behaviour = None`; `send`/`receive` delegate to `_behaviour`.
- **Imports (FIXED for bootloader)**: sys.path bootstrap (adds `python/`), then absolute `from commu_opti.generate_device_infos import generate_member_params`, `from commu_opti.plotting.plot_functions import plot_power_curves`, `from commu_opti.agent.utils import json_loader, json_safe`.
- `build_generic_info()`: deterministic date `dt.datetime(2025, 3, 15)`, location `(45.76, 4.83)` (Lyon), n_members=3, nb_of_days=1, deltat=1, horizon=24, total_time=24. Calls `generate_member_params(n_members=3, nb_of_days=1, deltat=1, horizon=24, date=date, location=location)`. `community_params` dict: `n_members, nb_of_days, deltat, horizon, total_time, socios, method="admm", solving_method="admm", calc_ref=True, rho=1e-8, power_max_random=1000, eps_r=1e-2, eps_s=1e-2, max_iter=100, solver="gurobi", solver_options={"MIPGap": 1e-6, "FeasibilityTol": 1e-6, "OptimalityTol": 1e-6}, bat_exchange=True`. Returns `{"date": date.isoformat(), "location": list(location), "weather": weather, "price_options": price_options, "community_params": community_params}`.
- `plot_results(results)`: plots `aggregated_powers` (excluding "devices") via `plot_power_curves(total_time, deltat, powers, title="Aggregated community powers (ADMM)", xlabel="Time (h)", ylabel="Power (W)")`.
- `ObserverBehaviour(CyclicBehaviour)`: `on_start` sets `_behaviour`, `aggregator_jid = f"aggregator@{self.agent.jid.domain}"`, `await asyncio.sleep(2)` (wait for aggregator), builds generic_info, sends `{"generic_info": json_safe(generic_info)}` type_="generic_info". `run`: receives (timeout=1); "results" → `plot_results` + `await self.agent.stop()`; "error" → log + stop.
- `setup()` adds ObserverBehaviour.

### `python/commu_opti/agent/utils.py`
- `json_safe(value)`: pyo Param/Var via `extract_values()`; dicts with tuple keys → `"i,j"` string keys; sets → lists; numpy arrays → lists; numpy generics → `.item()`.
- `restore_tuple_keys(value)`: converts `"i,j"` string keys back to `(i, j)` tuples recursively (single-element tuples → scalar).
- `json_loader(json_string)`: accepts dict/list or JSON str; recursively coerces str→int/float/bool via `_coerce_scalar`/`_coerce`; returns None on error. **NOTE: coerces VALUES, not dict KEYS — string keys stay strings** (handled by `restore_tuple_keys`).

### `python/commu_opti/agent/__init__.py`
- `from peak import Agent, OneShotBehaviour`.

## 3. Codebase — community layer

### `python/commu_opti/community/community_agent.py` (Phase 4 — fixes, ADMM only)
- `community.__init__(members, **kwargs)`: **PURE CONSTRUCTOR** — no auto calc_ref/build_model. Comment: "NOTE: __init__ is a pure constructor. The async steps (calc_ref_values, build_model) are run explicitly by the caller (the aggregator agent)." Sets `agent=None`, `mod=pyo.ConcreteModel()`, `members_id=[0..n-1]`, `current_members_id`, `member_set`, `time_set`, `socio` (averaged), `ref_values=[1,1,1,1]`, `results={}`.
- `build_model(**kwargs)` async (ADMM branch): `commu = {"members_id": self.members_id[:], "member_set": set(self.member_set), "current_members_id": self.current_members_id[:]}`; `await self.agent.add_all_to_community(commu, self.members_id, message_name=message_name)`; `await self.agent.build_members_model(message_name, send_message=True, **kwargs)`; `self.build_admm(**kwargs)`.
- `calc_ref_values(**kwargs)` async: `ref_member_values = await self.agent.request_ref_values_members(**kwargs, from_community=True)`; sums per member; zero-check normalization (k==3 → 1).
- `build_admm(**kwargs)`: `U_rec`/`U_sent` pyo Params (2D, member_set×time_set), `rho` Param, `sent_k_1`/`rec_k_1` Params, `rec_repr`/`sent_repr` Vars (NonNegativeReals), constraints `sent_only_admm`, `rec_only_admm`, `ii_rule_centralized`, `sqr_pena_expr1`/`sqr_pena_expr2`, `obj = pyo.Objective(expr=self.mod.rho/2*(sqr_pena_expr1 + sqr_pena_expr2))`.
- `init_admm(init_function_, time_set, current_members_id, **kwargs)` async: "random" → `rec_k, sent_k, z_k, z2_k` as `{(i,t): np.random.rand() * power_max_random}`; "heuristic" → heuristic_optimization, `await self.agent.update_members_model(message_name="Init ADMM", send_message=False, custom_active_id=active_members)`, `await self.agent.init_members(rec_k, sent_k, message_name="Init ADMM", send_message=True)`, `self.mod.rec_repr.set_values(z_k)`, `self.mod.sent_repr.set_values(z2_k)`. Returns `(rec_k, sent_k, z_k, z2_k)`.
- `optimize_admm(solver, **kwargs)` async: rho default 1, eps_r/eps_s default 1e-2, max_iter default 10, solver_options default `{"MIPGap": 1e-6, "FeasibilityTol": 1e-6, "OptimalityTol": 1e-6}`. `rec_k, sent_k, z_k, z2_k = await self.init_admm(...)`. Loop: `member_args = {"rho": rho, "z_k": z_k, "z2_k": z2_k, "u_k": self.U_sent, "u2_k": self.U_rec}`; `for_sent_k_1, for_rec_k_1, objs, penas = await self.agent.admm_step(member_args, solver, solver_options)`; `self.mod.sent_k_1[i, t].set_value(for_sent_k_1[i][t])`; `self.optimize(solver, options=solver_options)`; residuals via `dico_to_numpy` (i*len2 + t indexing); `U_numpy = U_numpy + x_k_1_numpy - z_k_1_numpy`; `z_k = rec_repr_values; z2_k = sent_repr_values`; rho update (wait_iter 20, ×1.2); `self.U_rec.store_values({(i,t): U_numpy[i*len2 + t]...})`; `await self.aggregate_distributed_information()` in loop; returns `not(r_k > eps_r or s_k > eps_s)`.
- `aggregate_distributed_information(privacy=0, from_memory=False)` async: `await self.agent.receive_member_information(privacy=privacy, from_memory=from_memory)`; reads `self.agent.members_power`/`members_obj`; builds `results['members_{i}']`, `results['aggregated_powers']`, `results['aggregated_objs']`, `results['power_exchange_commu']`.
- `full_optimization(solver, solving_method_, **kwargs)` sync: "admm" branch → `self.optimize_admm(solver, **kwargs)` (NO await — sync context) + `self.aggregate_distributed_information()` (NO await) + comment about repair_admm_solution being skipped. **Agent path does NOT use full_optimization** — aggregator calls individual async steps.
- `repair_admm_solution`: still present (call skipped only) — requires local member model objects, not available in agent mode.
- `optimize(solver, **options)`: `solve_model(self.mod, solver, **options)`; if `self.kwargs["method"] == "centralized"` records solving_status.

### `python/commu_opti/community/member_agent.py` (member MODEL)
- `member.__init__(devices, socio, id_, **kwargs)`: if `method != "centralized"` → `build_model(**kwargs)`; if `calc_ref` → `calc_ref_values` + `build_model`. Sets `self.agent = None` (twice), `self.commu = None`, `self.full_commu = None`.
- `add_to_community(commu, id_)`: sets `commu`, `full_commu`, `id`.
- `fetch_P_exchange(**kwargs)`: if `self.commu is None` → `members_id = [self.id]`, `current_members_id = [self.id]`; else from `self.commu["members_id"]`/`["current_members_id"]`. Sets `m.member_set = pyo.Set(initialize=members_id)`, `m.active_members = pyo.Param(members_id, initialize={i: 1 if i in current_members_id else 0...}, mutable=True)`, `self.P_rec = pyo.Var(self.time_index, within=pyo.NonNegativeReals, initialize=0)`, `m.no_self_exchange = pyo.Constraint(self.time_index, rule=no_self_exchange)`.
- `build_model(**kwargs)`: `m.commu = pyo.Param(initialize=(int(self.commu is None) + 1)%2, within=pyo.Binary, mutable=True)`; `m.id = pyo.Param(initialize=self.id, mutable=True)`; if `self.commu is None or kwargs.get("heuristic") == True` → fixes P_sent=0; `bat_exchange` branch creates charging/P_bat_plus/P_bat_minus; price_buy/price_sell Params from `eco_args["cost_grid_buy"/"cost_grid_sell"]`; obj_expr with socio weights; `build_objective(**kwargs)`.
- `build_objective(**kwargs)`: **z_k/u_k/z2_k/u2_k are 2D `pyo.Param(m.member_set, self.time_index, initialize=0, mutable=True)`** (FIXED — was 3D); `m.sqr_pena_expr = pyo.Expression(expr=sum(((m.P_rec[t] - m.z_k[id_, t] + m.u_k[id_, t])/1000)**2 for t in self.time_index) + sum(((self.P_sent[t] - m.z2_k[id_, t] + m.u2_k[id_, t])/1000)**2 for t in self.time_index))`; `m.obj = pyo.Objective(expr=m.obj_expr + m.rho/2*m.sqr_pena_expr, sense=pyo.minimize)` (optional `help_surplus_admm2` adds `1e-6*sum(P_rec*P_sent)`).
- `calc_ref_values(**kwargs)`: `self.commu = None`; `self.ref_values = [1 for k in range(4)]`; `build_model(**kwargs)`; `fix_device_values()`; solve with `ref_solver` (default "gurobi"), options `{"MIPGap": 0.01}`; `self.ref_values = [pyo.value(self.price), pyo.value(self.enviro), pyo.value(self.auto), pyo.value(self.confort)]`; if `not from_community` → zero-check normalization; if `not kwargs.get("no_clear_ref", False)` → `unfix_device_values()`, `clear_model()`, `self.commu = self.full_commu`. Returns bool flag.
- `update_params_admm(**kwargs)`: `rho.set_value(kwargs.get("rho", 1))`; `z_k.store_values(...)`, `u_k`, `z2_k`, `u2_k`; optional active_members.
- `init_values(**kwargs)`: `P_rec.set_values(kwargs.get("rec_0", {}))`, `P_sent.set_values(kwargs.get("sent_0", {}))`, `P_self.set_values(kwargs.get("Self", {}))`.
- `self_optimize(solver, **options)`: `solve_model(self.mod_member, solver, **options)`.
- `send_power_information(privacy=0, until=None, from_memory=False)` → dict `{P_cons, P_prod, P_bat, P_rec, P_sent, P_self, P_grid, P_grid_plus, P_grid_minus, devices}` (lists of `pyo.value`).
- `send_obj_information(keys_not_to_send=None, from_memory=False)` → dict `{Objective, price, price_operation, price_invest, enviro, auto, comfort, comfort_flex, comfort_white_goods, comfort_EV}`.

### `python/commu_opti/community/constraint_functions_members.py`
- `no_self_exchange(m, t)` → `return m.P_rec[t] == 0` (user's fix, committed in HEAD).

### `python/commu_opti/community/community.py` (original, reference)
- `__init__` does `calc_ref_values(**kwargs)` then `build_model(**kwargs)` — **confirms the order is correct**: calc_ref builds the model WITHOUT community (no exchanges), then build_model rebuilds WITH community. The agent path replicates this: `calc_ref_values` → `build_model`.

### `python/commu_opti/commu_builder.py`
- `define_devices(list_args, **kwargs)` — dispatches by `args["type"]` (white_good/flex/EV/fixed/device/AoN/PV/battery/water_heater).
- `define_members(list_args, **kwargs)` → `member(devices=devices, **args["parameters"], **kwargs)`.
- `define_community(members, **kwargs)` → `community(members, **kwargs)`.

### `python/commu_opti/generate_device_infos.py`
- `generate_member_params(**kwargs)` → `(params, date, weather, price_options)`; **now accepts `date` and `location` kwargs** (FIXED): `date = kwargs.get("date")` (falls back to random `dt.datetime(2025, 1, 1) + dt.timedelta(days=day_number)`), `lat, lon = kwargs.get("location", list_locations[np.random.randint(0, len(list_locations)-1)])`. Each param has `parameters` with `socio, calc_ref=False, id_, debug_ref=True, building, nb_people, presence_profile, bat_exchange, time_window=[date, date+timedelta(days=nb_of_days)], horizon, devices_futur`; `device_options = {"total_time": total_time, "deltat": deltat}`.
- `list_locations` (line 37): `[(50.63, 3.06), (50.63, 2.5), (45.76, 4.83), (45.76, 3.8), (43.3, 5.4), (43.4, 5.54), (43.6, 1.44), (43.5, 1.14), (47.22, -1.55), (47.22, -1.9)]`.
- `price_options`: `{"eco": {"cost_grid_buy": prices[:], "cost_grid_sell": -prices[:]*((prices[:]>0)/4 + (prices[:]<=0)*4), "cost_ex": 0, "cost_PV": 800, "PV_min": 0, "cost_bat": 0.5, "bat_min": 0}, "enviro": {"carbone_grid": 0.5, "carbone_commu": 0.1}, "auto": {"coef_auto": 1}, "pena": {"coef_pena": 1}, "confort": {"coef_p": 10e-5, "coef_t": 1, "coef_c": 10e-3}}`.

## 4. Design decisions (agreed)
1. **Observer = controller OUTSIDE community**; sends generic info (date, location, weather, prices, community params) + commands via **DIRECT messages** to aggregator.
2. **Members generate their OWN device data locally** via `generate_member_params` (adapted, n_members=1) from the generic info.
3. **ADMM only** — do NOT touch centralized branch of `community_agent.py`.
4. **Skip `repair_admm_solution`** for now → aggregator calls `optimize_admm` + `aggregate_distributed_information` directly.
5. **Direct-message registration** (members register with aggregator via direct messages).
6. **Member IDs = JID localpart** (`member_3` → 3).
7. `community.__init__` → pure constructor (no auto async calls).
8. **calc_ref/build_model order is correct**: `calc_ref_values` builds the model WITHOUT community (no exchanges, P_sent fixed), then `build_model` rebuilds WITH community. The agent path replicates this explicitly.

## 5. Message flow (ADMM)
```
members boot → join community → register with aggregator (direct msg)
observer → aggregator (direct): generic_info {date, location, weather, price_options, community_params}
aggregator: run_community_optimization
  → aggregator → community: generic_info (members generate device data + build model)
  → community.calc_ref_values → request_ref_values_members → members reply type="ref_values"
  → community.build_model → add_to_community + build_members_model (members rebuild local Pyomo models WITH community)
  → community.optimize_admm
      init_admm (random) → init_members (x_0, Surplus)
      loop: update_member_model + request_member_optimization
            → members reply type="optimization_result" {rec, sent, obj, pena}
      aggregate_distributed_information (per iteration)
  → community.aggregate_distributed_information
aggregator → observer (direct): {"results": ...} type="optimization_results"
observer: plot_results → stop
```

## 6. Known issues / pending fixes (Phase 6)
1. **Aggregator never forwards `generic_info` to members** — **FIXED**: `run_community_optimization` now sends `{"generic_info": json_safe(generic_info)}` type_="generic_info" to the community room before `calc_ref_values`. Members generate their device data and build their model in `generic_info`.
2. **Aggregator's own echoed MUC messages** — **FIXED**: the Listener skips messages whose `msg.sender.resource == self.agent.jid.localpart` (the room broadcasts to all occupants incl. the sender). Without this guard, the aggregator's own `generic_info` broadcast would echo back and re-trigger `run_community_optimization` → infinite loop.
3. **`admm_step` rec/sent int keys** — `P_rec.extract_values()` returns `{0: v}` (int keys), JSON turns them into `"0"` strings, then `for_sent_k_1[i][t]` with int `t` → KeyError. `json_loader` coerces VALUES not KEYS. **User: json_loader handles it — do not care for now.**
4. **Member `generic_info`** — **FIXED**: `date` parsed with `dt.datetime.fromisoformat`; `price_options` stored in `self.price_options`; `n_members` stripped from community_params before `generate_member_params(n_members=1, ...)`.
5. **Member `build_members_model`/`request_ref_values_members`** — **FIXED**: `price_options` merged into build kwargs (`build_kwargs.update(self.price_options)` and `ref_kwargs = {**kwargs, **self.price_options}`). `member_agent.build_model` reads `eco`/`enviro`/`auto`/`confort` from kwargs (lines 335-352) — exactly the keys of `price_options` (plus unused `pena`).

## 7. Phase plan
- **Phase 5 (Todo 6) — mas.yaml + run script — DONE**: `python/commu_opti/agent/mas.yaml` created (same dir as agent files — required by the bootloader). `defaults: {domain: localhost, resource: main, ssl: false, log_level: info, log_folder: logs, log_file_mode: a, debug_mode: false, port: 5222}` + `agents: {observer: {file: observer.py}, aggregator: {file: aggregator.py}, member_0/1/2: {file: agent_house.py}}`. Member IDs derived from JID localpart (`member_0` → 0). Run from `python/commu_opti/agent/` with `peak start mas.yaml` (or `peak start commu_opti/agent/mas.yaml` from `python/`). Logs → `python/commu_opti/agent/logs/{localpart}.log` (observer.log, aggregator.log, member_0.log, member_1.log, member_2.log). **Verified locally WITHOUT launching**: ast.parse OK on all 3 files; bootloader-style top-level import OK (`importlib.import_module` with agent dir on sys.path → `aggregator.aggregator`, `agent_house.agent_house`, `observer.observer`); real PEAK parser (`execute_config_file` with bootloader monkeypatched) builds JIDs `observer@localhost/main`, `aggregator@localhost/main`, `member_0..2@localhost/main`.
- **Phase 6 (Todo 7) — Fix the 5 bugs above, then verify end-to-end — bugs FIXED, end-to-end run PENDING (user runs it)**: run the simulation with XMPP server running. Watch for: member registration timing (observer sleeps 2s in on_start); `receive_member_messages` waits for `len(self.members_jid)` messages; the `request_ref_values_members` flow; ADMM loop convergence; plotting at the end. Monitoring tools: per-agent log files in `python/commu_opti/agent/logs/`, XMPP server logs, the matplotlib plot at the end.
