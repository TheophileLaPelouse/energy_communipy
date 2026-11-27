import json
import logging
from typing import Any, Dict, List

from peak import Agent, CyclicBehaviour, JoinCommunity, Message
from ..community.community_agent import community


logger = logging.getLogger(__name__)


class aggregator(Agent):
    def __init__(self, *args, **kwargs):
        self.community_name = kwargs.pop("community_name", "community")
        super().__init__(*args, **kwargs)
        self.community = None
        self.community_jid = ""
        self.members_jid = []
        self.current_message = None
        
    
        

    class Listener(CyclicBehaviour):
        
        def init_message(self, jid, description="") : 
            mes = Message(to=jid)
            self.current_message[description] = mes
            
        async def send_message(self, description="") : 
            await self.current_message[description].send()
            del self.current_message[description]
        
        def add_to_community(self, member_jid, community_name, member_id):
            mes = self.current_message.get('Adding member {member_id} to community')
            mes.body = {'add_to_community': {'member_jid': member_jid, 'community_name': community_name, 'member_id': member_id}}
            
        
        
        async def request_member_data(self):
            message = Message(
                to=f"{self.agent.community_name}@conference.{self.agent.jid.domain}"
            )
            message.set_metadata("type", "request_data")
            await self.send_to_community(message)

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
                member_data = json.loads(message.body)
            except (json.JSONDecodeError, TypeError, UnicodeDecodeError):
                logger.warning("Ignoring invalid JSON member data from %s", sender)
                return

            if not isinstance(member_data, dict):
                logger.warning("Ignoring non-dictionary member data from %s", sender)
                return

            self.agent.add_member_data(sender, member_data)

    async def setup(self):
        self.add_behaviour(self.Listener())
