# ontomato-python:2
import json
from query_runtime import parameters
from proposal import prepare_table

print(json.dumps({"answer": prepare_table(parameters["proposal_json"], parameters["table_name"])}, ensure_ascii=False))
