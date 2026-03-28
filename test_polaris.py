from globus_compute_sdk.serialize import ComputeSerializer, CombinedCode
from globus_compute_sdk import Executor

uep_conf = {'account': "APSDataAnalysis", 'queue': 'debug',
            'config_key': 'module use /soft/modulefiles; module load conda; conda activate gc_test; which python; echo done!'}

epid = '9a947ba5-f537-4681-acf3-cc66485aadec' 

serializer = ComputeSerializer(
    strategy_code=CombinedCode()
)

def hello():
    import platform
    return f"Hello from Polaris' MEP: {list(platform.uname())}"

with Executor(endpoint_id=epid,
              user_endpoint_config=uep_conf, 
              serializer=serializer) as gce:

    fut = gce.submit(hello)

    res = fut.result()

    print(res)
