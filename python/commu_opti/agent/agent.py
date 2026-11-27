import json

from peak import Agent, JoinCommunity, LeaveCommunity, Message, CyclicBehaviour
from random import random
from asyncio import sleep

class member(Agent):

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.inertia = random()
        self.value = random()*100
        self.community_members = []
        self.aggregator_jid = ""

    class MemberBehaviour(CyclicBehaviour):

        async def on_start(self):
            await sleep(1)
            await self.wait_for(
                JoinCommunity(
                    "group1",
                    f"conference.{self.agent.jid.domain}"
                )
            )
            self.agent.community_members = [m.direct_jid for m in self.agent.communities["group1@conference.localhost"].members]
            for m in self.agent.community_members:
                if m.localpart == "la_voix_du_peuple" : 
                    self.agent.aggregator_jid = m
                    break

            msg = Message(
                to=f"group1@conference.{self.agent.jid.domain}"
            )
            msg.set_metadata("type", "greeting")
            msg.body = f"Good day from {self.agent.name}"

            await self.send_to_community(msg)

        async def run(self):

            msg = await self.receive(timeout=5)

            if not msg:
                return
            
            msg_type = msg.get_metadata("type")
            sender = msg.sender
            # print(f"Message received by {self.agent.jid.localpart} : ", msg_type, sender, msg.body, sender.domain)
            
            # Receive data to store
            if msg_type == "new_value" and sender.domain.endswith("localhost"): # Pas safe du tout, dans situation réelle faut absolument vérifier le sender 
                data = json.loads(msg.body)
                self.agent.value = data['new_value']
                self.agent.inertia = random()
                print(f"New value from {sender} received by {self.agent.jid.localpart} : ", data)
                return
                
            if msg_type == "request_data" and sender.domain.endswith("localhost"):
                to_send = Message(to=self.agent.aggregator_jid)
                to_send.set_metadata("type", "data")
                to_send.body = json.dumps({"inertia" : self.agent.inertia, "value" : self.agent.value})
                await self.send(to_send)
                print(f"values sent to {self.agent.aggregator_jid} by {self.agent.jid.localpart}")
                
                return

    async def setup(self):
        self.add_behaviour(self.MemberBehaviour())