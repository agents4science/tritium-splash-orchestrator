from globus_compute_sdk.serialize import ComputeSerializer, CombinedCode
from globus_compute_sdk import Executor

uep_conf = {'account': "APSDataAnalysis", 
            'config_key': 'module use /soft/modulefiles; module load conda; conda activate gc_test; which python; echo done!'}

epid = "fad4d968-8c9a-45ce-9fb4-60a9ab90be60" # sophia

serializer = ComputeSerializer(
    strategy_code=CombinedCode()
)

def hello():
    import platform
    return f"Hello from an MEP: {list(platform.uname())}"

gce_sophia =  Executor(endpoint_id=epid,
              user_endpoint_config=uep_conf, 
              serializer=serializer)

fut1 = gce_sophia.submit(hello)

# add a queue
uep_conf['queue'] = "debug"
epid = '9a947ba5-f537-4681-acf3-cc66485aadec'  # poalris

gce_polaris =  Executor(endpoint_id=epid,
              user_endpoint_config=uep_conf, 
              serializer=serializer)

fut2 = gce_polaris.submit(hello)


print(fut1.result())
print(fut2.result())
