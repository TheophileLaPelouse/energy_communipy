import json 

def json_loader(json_string) : 
    try : 
        return json.loads(json_string)
    except Exception as e : 
        print(f"Error while loading json string : {json_string}")
        print(e)
        return None