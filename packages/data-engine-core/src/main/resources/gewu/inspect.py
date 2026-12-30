# ontomato-python:2
import json
from query_runtime import parameters
from proposal import inspect_proposal

print(json.dumps({"answer": inspect_proposal(parameters["proposal_json"])}, ensure_ascii=False))
