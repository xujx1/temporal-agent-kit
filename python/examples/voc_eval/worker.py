import asyncio

from temporalio.client import Client
from temporalio.envconfig import ClientConfig
from temporalio.worker import Worker

from examples.voc_eval.activities import load_snapshot, read_report, recent_experiments
from examples.voc_eval.workflow import QUEUE, EvaluationAgent, SyntheticArm, SyntheticExperiment
from temporal_agent_kit.plugin import AgentKitPlugin
from temporal_agent_kit.utils.task_queue import task_queue_name


async def main() -> None:
    config = ClientConfig.load_client_connect_config()
    config.setdefault("target_host", "localhost:7233")
    client = await Client.connect(**config, plugins=[AgentKitPlugin()])
    worker = Worker(client, task_queue=task_queue_name(QUEUE),
                    workflows=[EvaluationAgent, SyntheticExperiment, SyntheticArm],
                    activities=[load_snapshot, read_report, recent_experiments])
    await worker.run()


if __name__ == "__main__":
    asyncio.run(main())
