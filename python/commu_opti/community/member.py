from . import pyo, dt, np
from .utils import calc_auto, calc_eco, calc_enviro, calc_pena_pow, calc_confort, calc_eco_total, calc_invest_cost
from ..opti.solving import debug_model, solve_model
from ..plotting.plot_functions import plot_power_curves
from .constraint_functions_members import *
from ..data.generate_data_V2 import generate_profile, profile_to_presence
from .rolling_functions import white_goods_rolling, EV_rolling
import time

import os
import json
path_file = os.path.dirname(os.path.abspath(__file__))
results_path = os.path.join(path_file, "../../results")

from .utils import centralized_methods

class member : 
    def __init__(self, devices, socio, id_, **kwargs) :
        method = kwargs.get("method", "centralized")   
        self.name = kwargs.get("name", f"member_{id_}")      
        self.socio = socio 
        self.socio_commu = self.socio 
        self.ref_values = kwargs.get("ref_values", [1 for k in range(len(socio)+1)])
        self.id = id_
        self.commu = None
        self.full_commu = None
        self.agent = None
        self.kwargs = kwargs
        self.deltat = kwargs.get("deltat", 1)
        self.total_time = kwargs.get("total_time", 24)
        
        self.scale = kwargs.get("scale", 1)
        
        self.mod_member = pyo.ConcreteModel()
        self.time_index = pyo.RangeSet(0, self.total_time - 1)
        
        self.P_disponible = kwargs.get("irradiance_profile", [0 for t in range(self.total_time)])
        self.P_prod = None
        self.P_cons = None 
        self.P_bat = None
        self.P_exchange = None
        self.PV_surface = None
        self.PV_present = False
        self.bat_present = False
        self.bat_cap = None        
        self.devices = devices 
        self.devices_name = [device.name for device in devices]
        
        self.prices_args = {}
        
        # For the rolling horizon optimization
        self.buiding = kwargs.get("building", None)
        self.nb_people = kwargs.get("nb_people", None)
        self.time_window = kwargs.get("time_window", None)
        self.horizon = kwargs.get("horizon", 24)
        # print(self.deltat, self.horizon)
        if self.time_window is not None : # Keep track of time for rolling horizon optimization
            self.current_window = [self.time_window[0], self.time_window[0] + dt.timedelta(hours=self.horizon*self.deltat)]
            self.total_time_window = int((self.time_window[1] - self.time_window[0]).total_seconds() / 3600 / self.deltat)
            self.time_window_index = [t for t in range(self.total_time_window)]
        self.current_time_index = [0, self.horizon - 1]
        self.device_futur = {}
        self.device_futur_memo = {}
        self.time_midnight = self.horizon
        self.presence_profile = kwargs.get("presence_profile", []) 
        
        self.generate_presence_profile(**kwargs)
            
        self.generate_device_futur(**kwargs)
        
        
        self.P_exchange_repr = None # Only used for admm
        # print("START BUILDING")
        
        self.def_irradiance = kwargs.get("def_irradiance", False)
        
        self.memory = {}
        
        if not method == "centralized" : 
            self.build_model(**kwargs)
            
        calc_ref = kwargs.get("calc_ref", True)
        if calc_ref :
            # print("C'est ICI")
            self.calc_ref_values(**kwargs)
            # print("Ou c'est après")
            self.build_model(**kwargs)
        # print("BUILDING MEMBER DONE")
        
    def generate_presence_profile(self, **kwargs) : 
        profile_method = kwargs.get("profile_method", None)
        if profile_method is None : 
            return
        if profile_method == "random" : 
            nb_of_days = int((self.time_window[1] - self.time_window[0]).total_seconds() / 3600 / 24)
            nb_of_days -= len(self.presence_profile) // int(24/self.deltat)
            for _ in range(nb_of_days) : 
                self.presence_profile += profile_to_presence(generate_profile(self.nb_people, False, self.deltat), self.nb_people)
        
        
                
    def generate_device_futur(self, **kwargs) :
        device_method = kwargs.get("device_method", "given")
        if device_method == "given" : 
            for d in self.devices : 
                self.device_futur[d.name] = kwargs.get(f"devices_futur", {}).get(d.name, {})
                for key, val in self.device_futur[d.name].items() : 
                    if isinstance(val, list) : 
                        self.device_futur[d.name][key] = val[:]
                    elif isinstance(val, dict) : 
                        self.device_futur[d.name][key] = val.copy()
                    else : 
                        self.device_futur[d.name][key] = val
                    
        # Other methods could be implemented here in the future.
            
    
    def add_to_community(self, commu, id_) :
        if hasattr(self.mod_member, 'commu'):
            self.mod_member.commu.set_value(1)
        self.commu = commu  
        self.full_commu = commu # Used for being able to optimize the member without a community and recover it after.
        self.id=id_
    
    def calc_profile(self, deltat=1) : 
        """
        Take all the devices and compute the consumed power, the produced power, the power exchange to batteries.
        """
       
        self.P_cons = pyo.Expression(self.time_index, rule=rule_pcons)
        self.P_bat = pyo.Expression(self.time_index, rule=rule_pbat)
        self.PV_surface = pyo.Expression(rule=rule_PV_surface)
        self.bat_cap = pyo.Expression(rule=bat_cap_rule)
        self.P_prod = pyo.Expression(self.time_index, rule=rule_p_prod)
        m = self.mod_member
        m.P_cons = self.P_cons 
        m.P_bat = self.P_bat
        m.PV_surface = self.PV_surface
        m.bat_cap = self.bat_cap
        m.P_prod = self.P_prod
        
        m.p_confort = pyo.Expression(self.time_index, rule=rule_p_confort)
        m.t_confort = pyo.Expression(rule=rule_t_confort)
        m.charge_comfort = pyo.Expression(self.time_index, rule=rule_charge_confort)
        
        
    def fetch_P_exchange(self, **kwargs) :
        """
        Fetch the power coming from the grid   
        """
        method = kwargs.get("method", "centralized")
        m = self.mod_member
        if method in centralized_methods : 
            
            self.P_exchange = pyo.Expression(self.time_index, rule=simple_power_exchange_sum_centralized)
            m.P_exchange = self.P_exchange
            
        elif method=="admm" : 
            if self.commu is None : 
                members_id = [self.id]
                current_members_id = [self.id]
            else : 
                members_id = self.commu["members_id"]
                current_members_id = self.commu["current_members_id"]
                
            m.member_set = pyo.Set(initialize=members_id)
            m.active_members = pyo.Param(members_id, initialize={i : 1 if i in current_members_id else 0 for i in members_id}, mutable=True)
            self.P_exchange_repr = pyo.Var(m.member_set, self.time_index, within=pyo.NonNegativeReals, initialize=0)
            m.P_exchange_repr = self.P_exchange_repr
            m.no_self_exchange = pyo.Constraint(self.time_index, rule=no_self_exchange)

            self.P_exchange = pyo.Expression(self.time_index, rule=simple_power_exchange_sum_admm)
            m.P_exchange = self.P_exchange
            
            # print("help_surplus_admm", kwargs.get("help_surplus_admm", False))
            if kwargs.get("help_surplus_admm", False) :
                m.exchange_surplus = pyo.Constraint(self.time_index, rule=surplus_or_exchange_admm)
        
        # elif method=="heuristic" : 
        #     print("HEURISTIC METHOD")
        #     print("step", kwargs.get("heuristic_step"))
            
        #     if kwargs.get("heuristic_step", 0)==0 :
        #         self.P_exchange = pyo.Var(self.time_index, initialize=0, mutable=True, within=pyo.Reals)
        #         m.P_exchange = self.P_exchange 
        #         m.P_exchange.fix()
        #     else : 
        #         self.P_exchange.unfix()
        
    def update_model_admm(self, custom_active_id=None) : 
        # For now just update the list of active members
        current_id = self.commu["current_members_id"] if self.commu is not None else [self.id]
        ids = self.commu["members_id"] if self.commu is not None else [self.id]
        m = self.mod_member
        if custom_active_id is not None : 
            m.active_members.store_values({i : 1 if i in custom_active_id else 0 for i in ids})
        else : 
            m.active_members.store_values({i : 1 if i in current_id else 0 for i in ids})
    
    def build_objective(self, **kwargs) :
        method = kwargs.get("method", "centralized")
        if method in centralized_methods :
            self.mod_member.obj = pyo.Objective(expr=self.mod_member.obj_expr, sense=pyo.minimize)
            
        elif method == "admm" :
            id_ = self.id
            m = self.mod_member
            
            if not hasattr(m, "rho") : 
                rho = pyo.Param(initialize=1, mutable=True)
                z_k = pyo.Param(m.member_set, m.member_set, self.time_index, initialize=0, mutable=True)
                u_k = pyo.Param(m.member_set, m.member_set, self.time_index, initialize=0, mutable=True)
                z2_k = pyo.Param(m.member_set, self.time_index, initialize=0, mutable=True)
                u2_k = pyo.Param(m.member_set, self.time_index, initialize=0, mutable=True)
            
                m.rho = rho
                m.z_k = z_k
                m.u_k = u_k
                m.z2_k = z2_k
                m.u2_k = u2_k
            
            m.sqr_pena_expr = pyo.Expression(expr=sum(((m.P_exchange_repr[i, t] - m.z_k[i, id_, t] + m.u_k[i, id_, t])/1000)**2*m.active_members[i] 
                                                    for t in self.time_index 
                                                    for i in m.member_set)
                                                    + sum(((self.P_surplus[t] - m.z2_k[id_, t] + m.u2_k[id_, t])/1000)**2 
                                                          for t in self.time_index)
                                                    )
            if kwargs.get("help_surplus_admm2", False) : 
                m.pena_exchange = pyo.Expression(expr=1e-6*sum(m.P_exchange[t]*m.P_surplus[t] for t in self.time_index))
                m.obj = pyo.Objective(expr=m.obj_expr + m.rho/2*m.sqr_pena_expr + m.pena_exchange, sense=pyo.minimize)
            else : 
                m.obj = pyo.Objective(expr=m.obj_expr + m.rho/2*m.sqr_pena_expr, sense=pyo.minimize)

    def update_params_admm(self, **kwargs) :
        self.mod_member.rho.set_value(kwargs.get("rho", 1))
        self.mod_member.z_k.store_values(kwargs.get("z_k"))
        self.mod_member.u_k.store_values(kwargs.get("u_k"))
        self.mod_member.z2_k.store_values(kwargs.get("z2_k"))
        self.mod_member.u2_k.store_values(kwargs.get("u2_k"))
        if kwargs.get("active_members") : 
            self.mod_member.active_members.store_values(kwargs.get("active_members"))
        
    def init_values(self, **kwargs) :
        self.mod_member.P_exchange_repr.set_values(kwargs.get("x_k", {}))
        self.mod_member.P_surplus.set_values(kwargs.get("Surplus", {}))
        self.mod_member.P_self.set_values(kwargs.get("Self", {}))
        
    def admm_repair(self, P_exchange, P_surplus, solver, **solver_options) : 
        self.P_surplus.set_values(P_surplus)
        self.P_exchange_repr.set_values(P_exchange)
        self.P_surplus.fix()
        self.P_exchange_repr.fix()
        self.self_optimize(solver, options=solver_options)
        self.P_surplus.unfix()
        self.P_exchange_repr.unfix()
        
    # def update_devices(self, **kwargs) :
    #     for dev in self.devices : 
    #         dev.update_params(**kwargs)

    def build_model(self, **kwargs) :
        """
        Aggregate the devices model. And define the power balance contraints. 
        P_surplus is the power going to the grid, 
        P_self is the power used for self consumption that is not coming from or to the grid.
        """ 
        # print("Building model for member", kwargs)
        
        self.clear_model()
        
        m = self.mod_member
        
        m.time_index = self.time_index
        m.commu = pyo.Param(initialize=(int(self.commu is None) + 1)%2, within=pyo.Binary, mutable=True)
        m.id = pyo.Param(initialize=self.id, mutable=True)
        
        for k in range(len(self.devices)) : 
            if self.devices[k].__class__.__name__ == "PV" and self.def_irradiance : 
                self.devices[k].update_params(irradiance_profile=self.P_disponible)
                self.PV_present = True
            if self.devices[k].__class__.__name__ == "battery" :
                self.bat_present = True
            
            setattr(m, f"device{k}", self.devices[k].mod)
            
        m.device_set = pyo.RangeSet(0, len(self.devices)-1)
            
        
        # print("ADDING DEVICES DONE")
        
        self.P_surplus = pyo.Var(self.time_index, within=pyo.NonNegativeReals, initialize=[0 for t in self.time_index])
        self.P_self = pyo.Var(self.time_index, within=pyo.Reals, initialize=[0 for t in self.time_index]) # Attention point de vigilance sur le signe 
        m.P_surplus = self.P_surplus
        m.P_self = self.P_self
        
        self.fetch_P_exchange(**kwargs)
                
        # print("FETCH EXCHANGES DONE")
        
        self.calc_profile()
        
        # print("CALC PROFILE")
        
        if self.commu is None or kwargs.get("heuristic") == True: 
            for t in self.time_index :
                self.P_surplus[t].fix(0)
                
        self.P_grid_plus = pyo.Var(self.time_index, within=pyo.NonNegativeReals, initialize=[0 for t in self.time_index])
        self.P_grid_minus = pyo.Var(self.time_index, within=pyo.NonNegativeReals, initialize=[0 for t in self.time_index])
        m.P_grid_plus = self.P_grid_plus
        m.P_grid_minus = self.P_grid_minus
        
        # print("bat_exchange", kwargs.get("bat_exchange", False))
        if kwargs.get("bat_exchange", False) : 
            self.charging = pyo.Var(self.time_index, within=pyo.Boolean, initialize=[0 for t in self.time_index])
            self.P_bat_plus = pyo.Var(self.time_index, within=pyo.NonNegativeReals, initialize=[0 for t in self.time_index])
            self.P_bat_minus = pyo.Var(self.time_index, within=pyo.NonNegativeReals, initialize=[0 for t in self.time_index])
            m.charging = self.charging
            m.P_bat_plus = self.P_bat_plus
            m.P_bat_minus = self.P_bat_minus
            
            self.P_bat_p = pyo.Expression(self.time_index, rule=lambda m, t : self.P_bat_plus[t]*self.charging[t])
            self.P_bat_m = pyo.Expression(self.time_index, rule=lambda m, t : self.P_bat_minus[t]*(1 - self.charging[t]))
            m.P_bat_p = self.P_bat_p
            m.P_bat_m = self.P_bat_m
            
            m.P_bat_con = pyo.Constraint(self.time_index, rule=P_bat_con_false)
            m.P_prod_con = pyo.Constraint(self.time_index, rule=P_prod_constraint_false)
            m.P_grid_con = pyo.Constraint(self.time_index, rule=P_grid_constraint_false)

            self.P_self_prod = pyo.Expression(self.time_index, rule=P_self_prod_con_false)
            m.P_self_prod = self.P_self_prod
            
        else : 

            self.P_self_prod = pyo.Expression(self.time_index, rule=P_self_prod_con_true)  
            m.P_self_prod = self.P_self_prod
            
            m.P_prod_con = pyo.Constraint(self.time_index, rule=P_prod_constraint_true)
            m.P_grid_con = pyo.Constraint(self.time_index, rule=P_grid_constraint_true)
        # Warning : works onlly if selling price lower than buying price
        
        # print("PGRID + and - DEFINED")
        
        functions = kwargs.get("functions", []) # format = [f(pcons, pbat, pexchange pgrid), ...]
        eco_args = kwargs.get("eco", {})
        eco_args["deltat"] = self.deltat
        eco_args["total_time"] = self.total_time
        eco_args["ref"] = self.ref_values[0]
        price_buy = eco_args.get("cost_grid_buy", [1 for k in range(self.total_time)])
        price_sell = eco_args.get("cost_grid_sell", [-0.25 for k in range(self.total_time)])
        m.price_buy = pyo.Param(self.time_index, initialize={t : price_buy[t] for t in self.time_index}, mutable=True)
        m.price_sell = pyo.Param(self.time_index, initialize={t : price_sell[t] for t in self.time_index}, mutable=True)
        
        
        
        enviro_args = kwargs.get("enviro", {})
        enviro_args["ref"] = self.ref_values[1]
        
        auto_args = kwargs.get("auto", {})
        auto_args["ref"] = self.ref_values[2]
        
        confort_args = kwargs.get("confort", {})
        confort_args["ref"] = self.ref_values[3]
        
        self.prices_args["eco"] = eco_args
        self.prices_args["enviro"] = enviro_args
        self.prices_args["auto"] = auto_args
        self.prices_args["confort"] = confort_args
        
        m.obj_expr = pyo.Expression(expr=calc_eco_total(self.P_grid_plus, self.P_grid_minus, self.P_exchange, self.PV_surface, self.PV_present, self.bat_cap, self.bat_present, m.price_buy, m.price_sell, **eco_args)*self.socio[0]
                                     + calc_enviro(self.P_grid_plus, self.P_exchange,self.P_self, **enviro_args)*self.socio[1]
                                     + calc_auto(self.P_grid_plus, self.P_grid_minus, **auto_args)*self.socio[2]
                                     + calc_confort(m.p_confort, m.t_confort, m.charge_comfort, **confort_args)*self.socio[3]
                                     + sum(f(self.P_cons, self.P_bat, self.P_exchange, self.P_grid_plus, self.P_grid_minus) for f in functions)/self.ref_values[-1]
                                    #  + calc_pena_pow(m.p_excess_l, m.p_excess_u, **pena_args)
                                     )
        
        self.build_objective(**kwargs)
        
        # m.obj = pyo.Objective(expr=m.obj_expr, sense=pyo.minimize)
        
        self.price = pyo.Expression(expr=calc_eco_total(self.P_grid_plus, self.P_grid_minus, self.P_exchange, self.PV_surface, self.PV_present, self.bat_cap, self.bat_present, m.price_buy, m.price_sell, **eco_args))
        self.price_operation = pyo.Expression(expr=calc_eco(self.P_grid_plus, self.P_grid_minus, self.P_exchange, m.price_buy, m.price_sell, **eco_args))
        self.price_invest = pyo.Expression(expr=calc_invest_cost(self.PV_surface, self.PV_present, self.bat_cap, self.bat_present, **eco_args))
        self.enviro = pyo.Expression(expr=calc_enviro(self.P_grid_plus, self.P_exchange,self.P_self, **enviro_args))
        self.auto = pyo.Expression(expr=calc_auto(self.P_grid_plus, self.P_grid_minus, **auto_args))
        self.confort = pyo.Expression(expr=calc_confort(m.p_confort, m.t_confort, m.charge_comfort, **confort_args))
        
        m.price = self.price
        m.price_operation = self.price_operation
        m.price_invest = self.price_invest
        m.enviro = self.enviro
        m.auto = self.auto
        m.confort = self.confort
        
        
        return
    
    # def prices_param(self, **kwargs) : 
    #     deltat = kwargs.get("deltat", 1)
    #     carbone_grid = kwargs.get("carbone_grid", 1)
    #     carbone_commu = kwargs.get("carbone_commu", 0.5)
    #     ref_value = kwargs.get("ref", 1)
    
    def clear_model(self):
        # Remove all variables from the model while keeping other components like devices
        vars_to_remove = [attr for attr in dir(self.mod_member) if isinstance(getattr(self.mod_member, attr), (pyo.Var, pyo.Expression, pyo.Constraint, pyo.Objective, pyo.Set, pyo.RangeSet, pyo.Param))]
        for var in vars_to_remove:
            delattr(self.mod_member, var)
        
        
    def calc_ref_values(self, **kwargs) : 
        """
        Run the optimization with some default values to get reference values for normalization of the different criteria
        """
        self.commu = None
        self.ref_values = [1 for k in range(4)]
        
        kwargs["method"] = "centralized"
        self.build_model(**kwargs)
        self.fix_device_values()
        if kwargs.get("debug_ref", False) :
            print("DEBUG REF")
            self.debug_model()
        
        solver = kwargs.get("ref_solver", "gurobi")
        lp_ref = kwargs.get("ref_lp", False)
        if lp_ref :
            self.mod_member.write('member.lp', io_options={'symbolic_solver_labels': True})
        results = solve_model(self.mod_member, solver, options=kwargs.get("ref_options", {"MIPGap" : 0.01}))
        
        # print("\nOPTIMIZED REF", results.solver.termination_condition.name)
        
        self.ref_values = [pyo.value(self.price), pyo.value(self.enviro), pyo.value(self.auto), pyo.value(self.confort)]
        
        flag = str(results['Solver'][0]['Status']) == 'ok'
        from_community = kwargs.get("from_community", False)
        if not from_community :
            for k in range(len(self.ref_values)) :
                if self.ref_values[k] == 0 and k != 3 : 
                    print("WARNING : REF VALUE IS 0, PROBLEM IN NORMALIZATION, REF VALUES : ", self.ref_values)
                    self.ref_values = [1 for val in self.ref_values]
                    print("REF VALUES SET TO 1")
                    break
                if self.ref_values[k] == 0 and k == 3 : 
                    self.ref_values[k] = 1 # Confort is not studied in this case 
        
        if not kwargs.get("no_clear_ref", False) :
            self.unfix_device_values()
            self.clear_model()
            self.commu = self.full_commu
            if self.commu is not None : 
                self.mod_member.commu.set_value(1)
        return flag
                    
    def fix_device_values(self) : 
        # Fix the variables 
        t0=time.time()
        for d in self.devices : 
            # if white goods
            if d.__class__.__name__ == "white_good" : 
                k = 0
                while k < self.total_time and d.mod.used_time[k].value == 1 : 
                    u = 0
                    while u < self.total_time and d.mod.available_time_set[k, u].value == 0 : 
                        u+=1
                    div = (d.mod.t_wanted[k].value + u)/2
                    starting_time = int(div)
                    if starting_time != div and div!=0 : 
                        starting_time += 1 
                    diff = starting_time - d.mod.t_wanted[k].value
                    if diff == 0 : 
                        while u < self.total_time and d.mod.available_time_set[k, u].value == 1 : 
                            u+=1
                        u -= 1
                        div = (d.mod.t_wanted[k].value + u)/2
                        starting_time = int(div)
                        if starting_time != div and div!=0 : 
                            starting_time += 1
                        diff = starting_time - d.mod.t_wanted[k].value
                    if diff >= 0 :
                        d.mod.starting_time_plus[k].fix(diff)
                        d.mod.starting_time_minus[k].fix(0)
                    else :
                        d.mod.starting_time_plus[k].fix(0)
                        d.mod.starting_time_minus[k].fix(-diff)
                    k += 1
                        
            elif hasattr(d.mod, "E") : 
                # A lot of constraint particularly for EV, so fix Pcons to 0 and then deactivate constraints
                for t in d.mod.t_set :
                    getattr(d.mod, "Pcons")[t].fix(0)
                for c in d.mod.component_objects(pyo.Constraint, active=True) :
                    c.deactivate()
            elif d.__class__.__name__ == "AoN" : 
                nb_activation_needed = int(d.energy_needed/d.power_needed) + int(d.energy_needed%d.power_needed != 0)
                spread_indices = set()
                for i in range(nb_activation_needed) : 
                    spread_indices.add(round(i*(self.total_time-1)/(nb_activation_needed)))
                for t in range(self.total_time) : 
                    if t in spread_indices : 
                        d.mod.on_off[t].fix(1)
                    else : 
                        d.mod.on_off[t].fix(0)
            elif d.__class__.__name__ == "flex" : 
                for t in d.mod.t_set : 
                    getattr(d.mod, "Pcons")[t].fix((d.p_range[t][1] + d.p_range[t][0])/2)
        # print("How much time for fixing :", time.time() - t0)
                    
    def unfix_device_values(self) :
        # Unfix the variables
        for d in self.devices : 
            # if white goods
            if hasattr(d.mod, "t_confort_lvl") : 
                k = 0
                while k < self.total_time and d.mod.used_time[k].value == 1 :
                    if d.mod.starting_time_plus[k].fixed :
                        d.mod.starting_time_plus.unfix()
                        d.mod.starting_time_minus.unfix()
                    k+=1
                
            elif hasattr(d.mod, "E") : 
                # A lot of constraint particularly for EV, so fix Pcons to 0 and then deactivate constraints
                for t in d.mod.t_set :
                    getattr(d.mod, "Pcons")[t].unfix()
                for c in d.mod.component_objects(pyo.Constraint) :
                    c.activate()
            elif d.__class__.__name__ == "AoN" :
                for t in range(self.total_time) : 
                    d.mod.on_off[t].unfix()
            elif d.__class__.__name__ == "flex" :  
                for t in d.mod.t_set : 
                    getattr(d.mod, "Pcons")[t].unfix()
                    
    # def scale_power_model(self, scale) : 
    #     """
    #     Scale the power of the model by a factor. Useful for improving the performance of the optimization.
    #     """
    #     Powers_to_scale = ['P_bat','P_cons','P_prod','bat_cap'] # Others are defined regarding these ones
    #     for power in Powers_to_scale :
    #         if hasattr(self.mod_member, power) : 
                    
    def send_power_information(self, privacy=0, until=None, from_memory=False) : 
        """
        Send the power information to the community. Privacy is a parameter varying between 0 and some integers.
        The higher the number, the less information is shared. For now only 0 is implemented
        """
        
        if until is None : 
            until = self.total_time
            
        powers_name = ["P_cons", "P_prod", "P_bat", "P_exchange", "P_surplus", "P_self", "P_grid", "P_grid_plus", "P_grid_minus", "devices"]
        powers = {}
        if from_memory : 
            for pow in powers_name : 
                if pow == "devices" :
                    powers[pow] = {d.name : self.memory[pow].get(d.name, [0 for t in range(until)]) for d in self.devices}
                else :
                    powers[pow] = self.memory.get(pow, [0 for t in range(until)])
                
        else : 
            powers = {
                "P_cons": [pyo.value(self.P_cons[t]) for t in range(until)],
                "P_prod": [pyo.value(self.P_prod[t]) for t in range(until)],
                "P_bat": [pyo.value(self.P_bat[t]) for t in range(until)],
                "P_exchange": [pyo.value(self.P_exchange[t]) for t in range(until)],
                "P_surplus": [pyo.value(self.P_surplus[t]) for t in range(until)],
                "P_self": [pyo.value(self.P_self[t]) for t in range(until)], 
                "P_grid": [pyo.value(self.P_grid_plus[t] - self.P_grid_minus[t]) for t in range(until)],
                "P_grid_plus": [pyo.value(self.P_grid_plus[t]) for t in range(until)],
                "P_grid_minus": [pyo.value(self.P_grid_minus[t]) for t in range(until)],
            }
            powers["devices"] = {d.name : [pyo.value(d.mod.Pcons[t]) for t in range(until)] for d in self.devices}
        
        # In the future could send a json for working as an agent.
        return powers
    
    def send_obj_information(self, keys_not_to_send=None, from_memory=False) : 
        
        if not from_memory : 
            objs = {
                "Objective" : pyo.value(self.price*self.socio[0] + self.enviro*self.socio[1] + self.auto*self.socio[2] + self.confort*self.socio[3]),
                "price" : pyo.value(self.price),
                "price_operation" : pyo.value(self.price_operation),
                "price_invest" : pyo.value(self.price_invest),
                "enviro" : pyo.value(self.enviro),
                "auto" : pyo.value(self.auto),
                "comfort" : pyo.value(self.confort), 
                "comfort_flex" : pyo.value(sum(self.mod_member.p_confort[t] for t in self.time_index)),
                "comfort_white_goods" : pyo.value(self.mod_member.t_confort),
                "comfort_EV" : pyo.value(sum(self.mod_member.charge_comfort[t] for t in self.time_index)),
            }
            # print("flex", objs["comfort_flex"], "white goods", objs["comfort_white_goods"], "EV", objs["comfort_EV"])
        else :
            objs = self.memory["Objs"].copy()
        if keys_not_to_send is not None :
            for key in keys_not_to_send :
                objs.pop(key, None)
        return objs
                    
    def keep_in_memory(self) : 
        """Store information that needs to be stored between each updates
        """
        # print(self.current_time_index)
        for d in self.devices :
            if d.__class__.__name__ == "flex" : 
                if d.refus : 
                    d.memory["actual_temp"].append(d.p_range[0][1])
                else : 
                    d.memory["actual_temp"].append(pyo.value(d.Pcons[0])) 
                
                
            if d.__class__.__name__ == "white_good" :
                if self.current_time_index[0]%24==0 :
                    if not d.memory.get("start_pref") : 
                        d.memory["start_pref"] = []
                    d.memory['start_pref'] += d.start_pref[:]
                if self.device_futur[d.name].get('length', 0)==0 and pyo.value(d.mod.Pcons[0]) > 0 :
                    if not d.memory.get("actual_starts") : 
                        d.memory["actual_starts"] = []
                    d.memory["actual_starts"].append(self.current_time_index[0])
                    
            if d.__class__.__name__ == "EV" : 
                if not d.memory.get('comfort_charge_pena') : 
                    d.memory['comfort_charge_pena'] = []
                d.memory['comfort_charge_pena'].append(pyo.value(d.mod.comfort_charge[0]))
                    
        powers = self.send_power_information(until=1)
        for pow in powers : 
            if pow == "devices" :
                if not self.memory.get(pow) :
                    self.memory[pow] = {}
                for d in powers[pow] : 
                    if not self.memory[pow].get(d) : 
                        self.memory[pow][d] = []
                    self.memory[pow][d].append(powers[pow][d][0])
            else :
                if not self.memory.get(pow) : 
                    self.memory[pow] = []
                self.memory[pow].append(powers[pow][0])
        
        if not self.memory.get("price_buy") :
            self.memory["price_buy"] = []
            self.memory["price_sell"] = []
        self.memory['price_buy'].append(self.mod_member.price_buy[0].value)
        self.memory['price_sell'].append(self.mod_member.price_sell[0].value)
            
        # print("Pcons memory:", self.memory["P_cons"])
        
                    
    def rolling_horizon_update(self, new_weather, new_irradiance, new_prices, **kwargs) : 
        # Fix the values needed for each devices 
        general_only = kwargs.get("general_only", False)
        new_params = {"general" : {
            "weather" : new_weather,
            "irradiance_profile" : new_irradiance,
            }}
        
        if not general_only :
            self.time_midnight = (self.time_midnight - 1) % self.horizon
            new_params['general']["time_midnight"] = self.time_midnight
            self.current_window = [self.current_window[0] + dt.timedelta(hours=self.deltat), self.current_window[1] + dt.timedelta(hours=self.deltat)]
            self.current_time_index = [self.current_time_index[0] + 1, self.current_time_index[1] + 1]
            new_params["general"]["current_time_index"] = self.current_time_index[0]
            new_params["general"]["time_index_window"] = self.current_time_index
            new_params["general"]["presence_profile"] = self.presence_profile[self.current_time_index[0]:self.current_time_index[1]+1]
        
        # print("\nRolling horizon update, current time index:", self.current_time_index)
        price_buy = new_prices.get("price_buy", self.mod_member.price_buy.extract_values())
        price_sell = new_prices.get("price_sell", self.mod_member.price_sell.extract_values())
        self.mod_member.price_buy.store_values({t: price_buy[t] for t in self.time_index})
        self.mod_member.price_sell.store_values({t: price_sell[t] for t in self.time_index})

        for d in self.devices :
            if np.random.rand() < d.proba_refus : 
                d.refus = True
                
            if d.__class__.__name__ == "white_good" and not general_only : 
                # print("Avant", new_params.get(d.name, {}))
                white_goods_rolling(self.device_futur[d.name], self.total_time, self.current_time_index, d, new_params, remember=(self.current_time_index[0]%24==0), **kwargs)
                # print("APRès", new_params.get(d.name, {}))
                
            if d.__class__.__name__ == "AoN" and not general_only : 
                if pyo.value(d.mod.Pcons[0]) > 0 : 
                    energy_needed = d.mod.energy_needed_day.value - pyo.value(d.mod.Pcons[0])*self.deltat
                    if energy_needed < 0 :
                        energy_needed = 0
                    if not new_params.get(d.name):
                        new_params[d.name] = {}
                    # print('Pcons', d.mod.Pcons.extract_values())
                    # print("energy_needed for device", d.mod.energy_needed_day.value, "-", pyo.value(d.mod.Pcons[0])*self.deltat)
                    new_params[d.name]["energy_needed"] = energy_needed
                    
            if d.__class__.__name__ == "battery" and not general_only : 
                E0 = pyo.value(d.mod.E[1])
                # print("E0, E1 for battery", pyo.value(d.mod.E[0]), E0, "Power at t=0", pyo.value(d.mod.Pcons[0]))
                # For now no Eend as we will be on 24 hours so make sense to begin and end at the same level, but should be changed in due time
                if not new_params.get(d.name):
                    new_params[d.name] = {}
                new_params[d.name]["E0"] = E0
                new_params[d.name]["update_day_bat"] = kwargs.get("update_day_bat", True)
            
            if d.__class__.__name__ == "PV" : 
                if not new_params.get(d.name):
                    new_params[d.name] = {}
                # new_params[d.name]["irradiance_profile"] = new_irradiance
                
            if d.__class__.__name__ == "EV" and not general_only : 
                EV_rolling(self.current_time_index, self.device_futur[d.name], new_params, d)
            
            if general_only :
                d.update_params(**new_params["general"])
            else :
                d.update_params(**new_params["general"], **new_params.get(d.name, {}))
            
            # if d.__class__.__name__ == "flex" :
                
    def reset_horizon(self, weather, irradiance, prices, **kwargs) :
        new_params = {"general" : {
            "weather" : weather,
            "irradiance_profile" : irradiance,
            }}
        self.time_midnight = (self.horizon - 1) % self.horizon
        new_params['general']["time_midnight"] = self.time_midnight
        self.current_time_index = [0, self.horizon - 1]
        self.current_window = [self.time_window[0], self.time_window[0] + dt.timedelta(hours=self.horizon*self.deltat)]
        new_params["general"]["current_time_index"] = self.current_time_index[0]
        new_params["general"]["time_index_window"] = self.current_time_index
        new_params["general"]["presence_profile"] = self.presence_profile[self.current_time_index[0]:self.current_time_index[1]+1]
        
        price_buy = prices.get("price_buy", self.mod_member.price_buy.extract_values())
        price_sell = prices.get("price_sell", self.mod_member.price_sell.extract_values())
        self.mod_member.price_buy.store_values({t: price_buy[t] for t in self.time_index})
        self.mod_member.price_sell.store_values({t: price_sell[t] for t in self.time_index})
        
        self.generate_device_futur(device_method="given", devices_futur=self.device_futur_memo)
        
        for d in self.devices :
            if d.__class__.__name__ == "white_good" : 
                kwargs[d.name] = {}
                for key, value in d.memory['original'].items():

                    kwargs[d.name][key] = value[:]
                white_goods_rolling(self.device_futur[d.name], self.total_time, self.current_time_index, d, new_params, remember=(self.current_time_index[0]%24==0), **kwargs, reset=True)
                # print("After rolling function, other_changes:",  new_params[d.name]['other_changes']['start_pref'])
                
            if d.__class__.__name__ == "AoN" : 
                if pyo.value(d.mod.Pcons[0]) > 0 : 
                    energy_needed = d.mod.energy_needed_day.value
                    if energy_needed < 0 :
                        energy_needed = 0
                    if not new_params.get(d.name):
                        new_params[d.name] = {}
                    new_params[d.name]["energy_needed"] = energy_needed
                    
            if d.__class__.__name__ == "battery" : 
                E0 = d.memory['original']["E0"]
                if not new_params.get(d.name):
                    new_params[d.name] = {}
                new_params[d.name]["E0"] = E0
                new_params[d.name]["E_end"] = d.memory['original']["E_end"]
                new_params[d.name]["update_day_bat"] = kwargs.get("update_day_bat", True)
            
            if d.__class__.__name__ == "PV" : 
                if not new_params.get(d.name):
                    new_params[d.name] = {}
                # new_params[d.name]["irradiance_profile"] = new_irradiance
                
            if d.__class__.__name__ == "EV" : 
                if not new_params.get(d.name):
                    new_params[d.name] = {}
                new_params[d.name]["time_home"] = d.memory['original']["time_home"][:]
                new_params[d.name]["E0s"] = d.memory['original']["E0s"][:]
                new_params[d.name]["E_min"] = d.memory['original']["E_min"][:]
                new_params[d.name]["E_end"] = d.memory['original']["E_end"]
                
            d.update_params(**new_params["general"], **new_params.get(d.name, {}))
                
    def objectif_from_memory(self) :
        # Get last value that was not recovered in the updates.
        
        # Compute discomfort info
        power_confort = 0
        t_confort = 0
        for d in self.devices :
            power_confort, t_confort, charge_comfort = 0, 0, 0
            if d.__class__.__name__ == "flex" : 
                wanted_temp = d.memory.get("wanted_temp", [])
                actual_temp = d.memory.get("actual_temp", [])
                power_confort=sum([wanted_temp[k] - actual_temp[k] for k in range(len(wanted_temp))])
            
            if d.__class__.__name__ == "white_good" :
                start_pref = d.memory.get("start_pref", [])
                actual_starts = d.memory.get("actual_starts", [])
                # print(d.name, start_pref, actual_starts)
                # print("start_pref", start_pref, "actual_starts", actual_starts)
                for k in range(len(actual_starts)) :
                    t_confort += abs(start_pref[k] - actual_starts[k])
            
            if d.__class__.__name__ == "EV" : 
                comfort_charge_pena = d.memory.get("comfort_charge_pena", [])
                charge_comfort = sum(comfort_charge_pena)
                    
        # Compute all the objective values
        
        eco_args = self.prices_args.get("eco", {})
        eco_args["deltat"] = self.deltat
        eco_args["total_time"] = self.total_time
        eco_args["ref"] = self.ref_values[0]
        
        enviro_args = self.prices_args.get("enviro", {})
        enviro_args["ref"] = self.ref_values[1]
        
        auto_args = self.prices_args.get("auto", {})
        auto_args["ref"] = self.ref_values[2]
        
        confort_args = self.prices_args.get("confort", {})
        confort_args["ref"] = self.ref_values[3]
        
        pow = self.memory
        
        # print("In objectif_from_memory, ref values:", self.ref_values, "Cons", sum(pow['P_cons']))
        
        price_buy = self.memory.get("price_buy", [1 for k in range(self.total_time)])
        price_sell = self.memory.get("price_sell", [-0.25 for k in range(self.total_time)])
        price = pyo.value(calc_eco_total(pow["P_grid_plus"], pow["P_grid_minus"], pow["P_exchange"], self.PV_surface, self.PV_present, self.bat_cap, self.bat_present, price_buy, price_sell, **eco_args))
        price_operation = pyo.value(calc_eco(pow["P_grid_plus"], pow["P_grid_minus"], pow["P_exchange"], price_buy, price_sell, **eco_args))
        price_invest = pyo.value(calc_invest_cost(self.PV_surface, self.PV_present, self.bat_cap, self.bat_present, **eco_args))
        enviro = pyo.value(calc_enviro(pow["P_grid_plus"], pow["P_exchange"], pow["P_self"], **enviro_args))
        auto = pyo.value(calc_auto(pow["P_grid_plus"], pow["P_grid_minus"], **auto_args))
        confort = (power_confort*confort_args.get("coef_p", 1) + t_confort*confort_args.get("coef_t", 1) + charge_comfort*confort_args.get("coef_c", 1))/confort_args.get("ref", 1)
        
        obj = price*self.socio[0] + enviro*self.socio[1] + auto*self.socio[2] + confort*self.socio[3]
            
        self.memory["Objs"] = {
            "Objective" : obj,
            "price" : price,
            "price_operation" : price_operation,
            "price_invest" : price_invest,
            "enviro" : enviro,
            "auto" : auto,
            "comfort" : confort, 
            "comfort_flex" : power_confort,
            "comfort_white_goods" : t_confort,
            "comfort_EV" : charge_comfort
        }
        
        return
                
    def send_heuristic_values(self) : 
        m = self.mod_member
        return ({
            "P_surplus" : [pyo.value(m.P_grid_minus[t]) + pyo.value(m.P_surplus[t]) for t in range(self.total_time)],
            "P_need" : [pyo.value(m.P_grid_plus[t]) for t in range(self.total_time)]
        })
                    
    def drop_device(self, k) :
        if k < 0 : 
            k = len(self.devices) + k  
        dev = self.devices.pop(k)
        delattr(self.mod_member, f"device{k}")
        self.clear_model()
        return dev

    def create_agent(self) :
        return
    
    def debug_model(self, path=os.path.join(results_path, "debug")) : 
        path = os.path.join(path, f"member_{self.id}")
        debug_model(self.mod_member, file_path=path)
        
    def self_optimize(self, solver, **options) : 
        # self.mod_member.P_exchange_repr.pprint()
        results = solve_model(self.mod_member, solver, **options)
        return results
    
    def plot_power_curves(self, **kwargs) :
        plot_power_curves(**kwargs)
