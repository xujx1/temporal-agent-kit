import asyncio

from temporalio.client import Client
from temporalio.envconfig import ClientConfig
from temporalio.worker import Worker

from examples.personal_hub import activities
from examples.personal_hub.workflow import QUEUE, DocumentReport, DocumentWorkflow, ReviewReply
from temporal_agent_kit.plugin import AgentKitPlugin
from temporal_agent_kit.utils.task_queue import task_queue_name


def make_worker(client: Client) -> Worker:
    return Worker(
        client,
        task_queue=task_queue_name(QUEUE),
        workflows=[ReviewReply, DocumentReport, DocumentWorkflow],
        activities=[
            activities.load_review_skill,
            activities.model_turn,
            activities.read_document,
            activities.organize_document,
            activities.save_report,
        ],
    )


async def main() -> None:
    config = ClientConfig.load_client_connect_config()
    config.setdefault("target_host", "localhost:7233")
    client = await Client.connect(
        **config,
        plugins=[AgentKitPlugin(tools=[activities.lookup_policy])],
    )
    await make_worker(client).run()


if __name__ == "__main__":
    asyncio.run(main())
