from peak import OneShotBehaviour, Message

class add_to_community(OneShotBehaviour):
    def __init__(self, member_jid, community_name, member_id, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.member_jid = member_jid
        self.community_name = community_name
        self.member_id = member_id
        
        mes = self.agent.current_message[f"Adding member {self.member_id} to community"]
        if not mes.body : 
            mes.body['add_member']