import inspect
import json

from ..community.member_agent import member
from peak import Agent, JoinCommunity, LeaveCommunity, Message, CyclicBehaviour, OneShotBehaviour
from random import random
from asyncio import sleep
from .utils import json_loader

priority_list = ["add_to_community", "init_member", "update_member_model", "build_members_model", "request_ref_values_members", "request_member_optimization"]

class member(Agent):

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.community_members = []
        self.aggregator_jid = ""
        self.member_model = None
        self.current_message = {}
    
    def init_message(self, jid, description="") : 
        mes = Message(to=jid)
        self.current_message[description] = mes
        
    async def send_message(self, description="", to_community=False) : 
        if to_community :
            await self.send_to_community(self.current_message[description])
        else :
            await self.send(self.current_message[description])
        del self.current_message[description]
        
    async def receive_message(self, timeout=2) :
        msg = await self.receive(timeout=timeout)
        return msg
    
    async def parse_message(self, msg) : 
        sender = msg.sender
        if sender == self.aggregator_jid : 
            body = json_loader(msg.body)
            ordered_list = [key for key in priority_list if key in body] + [key for key in body if key not in priority_list]
            for key in ordered_list : 
                value = body[key]
                if hasattr(self, key) : 
                    # If the attribute is a coroutine function, await it
                    if inspect.iscoroutinefunction(getattr(self, key)):
                        results = await getattr(self, key)(**value)
                    else:
                        results = getattr(self, key)(**value)
                    return results
    
    def build_member_object(self, **kwargs) :
        self.member_model = member(**kwargs)
    
    def add_to_community(self, commu, member_id) :
        self.member_model.add_to_community(commu, member_id)
    def build_members_model(self, **kwargs) : 
        self.member_model.build_model(**kwargs)        
    async def request_ref_values_members(self, **kwargs) :
        ref_values = self.member_model.calc_ref_values(**kwargs)
        self.init_message(self.aggregator_jid, "ref_values")
        self.current_message["ref_values"].body = json.dumps({"ref_values" : ref_values})
        self.current_message["ref_values"].set_metadata("type", "ref_values")
        await self.send_message("ref_values")
    def update_member_model(self, **kwargs) : 
        self.member_model.update_model_admm(**kwargs)
    def init_member(self, x_0, Surplus) :
        self.member_model.init_values(rec_0=x_0, sent_0=Surplus)
    async def request_member_optimization(self, solver, solver_options) :
        self.member_model.self_optimize(solver, options=solver_options)
        rec = self.member_model.mod_member.P_rec.extract_values()
        sent = self.member_model.mod_member.P_sent.extract_values()
        obj = self.member_model.mod_member.obj_expr()
        pena = self.member_model.mod_member.rho/2*(self.member_model.mod_member.sqr_pena_expr())
        self.init_message(self.aggregator_jid, "optimization_result")
        self.current_message["optimization_result"].set_metadata("type", "optimization_result")
        self.current_message["optimization_result"].body = json.dumps({"rec" : rec, "sent" : sent, "obj" : obj, "pena" : pena})
        await self.send_message("optimization_result")

    class MemberBehaviour(CyclicBehaviour):

        async def on_start(self):
            await sleep(1)
            await self.wait_for(
                JoinCommunity(
                    "group1",
                    f"conference.{self.agent.jid.domain}"
                )
            )
            

        async def run(self):

            
                
                return
            
    class MemberOptimization(OneShotBehaviour):
            
        async def run(self):
            return

    async def setup(self):
        self.add_behaviour(self.MemberBehaviour())