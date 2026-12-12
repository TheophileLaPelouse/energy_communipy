import json
import logging
from typing import Any, Dict, List
from .utils import json_loader

from peak import Agent, CyclicBehaviour, JoinCommunity, Message
from ..community.community_agent import community


logger = logging.getLogger(__name__)


class aggregator(Agent):
    def __init__(self, *args, **kwargs):
        self.community_name = kwargs.pop("community_name", "community")
        super().__init__(*args, **kwargs)
        self.community = None
        self.community_jid = ""
        self.members_jid = {} # jid : member_id
        self.current_message = None
        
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


    async def receive_member_messages(self, type_, timeout=10) : 
        messages = {}
        while len(messages) < len(self.members_jid) : 
            msg = await self.receive(timeout=timeout)
            if not msg : 
                break
            if msg.sender in self.members_jid and msg.get_metadata("type") == type_ : 
                messages[msg.sender] = msg.body
        return messages
    
    async def add_to_community(self, member_jid, commu, member_id, send_message=False, message_name="") :
        if not message_name : 
            message_name = 'Adding member {member_id} to community'
        if not self.current_message.get(message_name) :
            self.init_message(member_jid, message_name)
        mes = self.current_message.get(message_name)
        mes.body = {'add_to_community': {'commu': commu, 'member_id': member_id}}
        if send_message : 
            await self.send_message(message_name)
            
    async def add_all_to_community(self, commu, member_id, send_message=False, message_name="") :
        jid = self.community_jid
        if not message_name : 
            message_name = 'Adding member {member_id} to community'
        if not self.current_message.get(message_name) :
            self.init_message(jid, message_name)
        mes = self.current_message.get(message_name)
        mes.body = {'add_to_community': {'commu': commu, 'member_id': member_id}}
        if send_message : 
            await self.send_message(message_name, to_community=True)
    
    async def build_members_model(self, message_name, send_message=False, **kwargs) : 
        jid = self.community_jid
        if not message_name : 
            message_name = 'Building members model for community {jid}'
        if not self.current_message.get(message_name) :
            self.init_message(jid, message_name)
        mes = self.current_message.get(message_name)
        mes.body = {'build_members_model': kwargs}
        if send_message : 
            await self.send_message(message_name, to_community=True)
            
    async def request_ref_values_members(self, **kwargs) : 
        jid = self.community_jid
        mes = self.current_message.get('Calculating reference values for member {jid}')
        if not mes : 
            self.init_message(jid, 'Calculating reference values for member {jid}')
            mes = self.current_message.get('Calculating reference values for member {jid}')
        mes.body = {'request_ref_values_members': kwargs}
        
        await self.send_message('Calculating reference values for member {jid}', to_community=True)
        answers = await self.receive_member_messages("ref_values", timeout=60)
        
        ref_values = [[0, 0, 0, 0] for k in range(len(self.members_jid))]
        for jid, ref_values in answers.items() :
            id_ = self.members_jid[jid]
            ref_values[id_] = json_loader(ref_values)
        return ref_values
    
    async def update_members_model(self, message_name="", send_message=False, **kwargs) : 
        jid = self.community_jid
        if not message_name : 
            message_name = 'Updating members model for community {jid}'
        mes = self.current_message.get(message_name)
        if not mes : 
            self.init_message(jid, message_name)
            mes = self.current_message.get(message_name)
        mes.body = {"update_member_model" : kwargs}
        
        if send_message :
            await self.send_message(message_name, to_community=True)
            
    async def init_members(self, x_0, Surplus, message_name="", send_message=False) :
        jid = self.community_jid
        if not message_name : 
            message_name = 'Initializing members for community {jid}'
        mes = self.current_message.get(message_name)
        if not mes : 
            self.init_message(jid, message_name)
            mes = self.current_message.get(message_name)
        mes.body = {"init_member" : {"x_0": x_0, "Surplus": Surplus}}
        
        if send_message :
            await self.send_message(message_name, to_community=True)
            
    async def request_member_optimization(self, solver, solver_options, message_name="", send_message=False) :
        jid = self.community_jid
        if not message_name : 
            message_name = 'Requesting member optimization for community {jid}'
        mes = self.current_message.get(message_name)
        if not mes : 
            self.init_message(jid, message_name)
            mes = self.current_message.get(message_name)
        mes.body = {"request_member_optimization" : {"solver" : solver, "solver_options" : solver_options}}
        
        if send_message :
            await self.send_message(message_name, to_community=True)
        
    async def admm_step(self, member_args, solver, solver_options) : 
        await self.update_members_model(message_name="admm_step", **member_args, send_message=False)
        await self.request_member_optimization(solver, solver_options, message_name="admm_step", send_message=True)
        results_members = await self.receive_member_messages("optimization_result", timeout=60)
        results = {"rec" : {}, "sent" : {}, "obj" : 0, "pena" : 0}
        for jid, result in results_members.items() :
            id_ = self.members_jid[jid]
            results["rec"][id_] = json_loader(result)["rec"]
            results["sent"][id_] = json_loader(result)["sent"]
            results["obj"][id_] += float(json_loader(result)["obj"])
            results["pena"][id_] += float(json_loader(result)["pena"])
        return results["rec"], results["sent"], results['obj'], results["pena"]
    
    class Listener(CyclicBehaviour):        

        async def on_start(self):
            self.agent.community_jid = (
                f"{self.agent.community_name}@conference.{self.agent.jid.domain}"
            )
            await self.wait_for(
                JoinCommunity(
                    self.agent.community_name,
                    f"conference.{self.agent.jid.domain}",
                )
            )
            await self.request_member_data()

        async def run(self):
            message = await self.receive(timeout=1)
            if not message:
                await self.request_member_data()
                return

            if message.get_metadata("type") != "data":
                return

            group = self.agent.communities.get(self.agent.community_jid)
            if group is None:
                logger.warning("Ignoring member data before joining the community")
                return

            community_senders = {str(member.direct_jid) for member in group.members}
            sender = str(message.sender)
            if sender not in community_senders:
                logger.warning("Ignoring member data from non-member %s", sender)
                return

            if not isinstance(message.body, (str, bytes, bytearray)):
                logger.warning("Ignoring non-text member data from %s", sender)
                return

            try:
                member_data = json_loader(message.body)
            except (json.JSONDecodeError, TypeError, UnicodeDecodeError):
                logger.warning("Ignoring invalid JSON member data from %s", sender)
                return

            if not isinstance(member_data, dict):
                logger.warning("Ignoring non-dictionary member data from %s", sender)
                return

            self.agent.add_member_data(sender, member_data)

    async def setup(self):
        self.add_behaviour(self.Listener())
