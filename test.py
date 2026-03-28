# /// script
# dependencies = [
#   "globus-compute-sdk==4.8.0",
# ]
# ///

from globus_compute_sdk import Executor

uep_conf = {'account': "APSDataAnalysis"}

epid = 'fad4d968-8c9a-45ce-9fb4-60a9ab90be60' 
#epid = '6e30e968-ab5c-4576-aeff-8befb175d7e4'  # Personal
gce = Executor(endpoint_id=epid, user_endpoint_config=uep_conf)

def hello():
    import platform
    return f"Hello from Sophia's MEP: {list(platform.uname())}"

fut = gce.submit(hello)

res = fut.result()

print(res)
