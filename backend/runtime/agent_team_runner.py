"""Lifecycle-owned coordinator for durable external-agent team runs."""
import asyncio


class AgentTeamRunner:
    def __init__(self, service, publish, interval=5):
        self.service, self.publish, self.interval = service, publish, interval
        self.task = None
        self.stopping = None

    async def start(self):
        if self.task and not self.task.done():
            return
        self.stopping = asyncio.Event()
        await asyncio.to_thread(self.service().recover_startup)
        self.task = asyncio.create_task(self.run(), name="kingdom-agent-teams")

    async def stop(self):
        if self.task:
            self.stopping.set()
            await self.task
            self.task = None

    async def run(self):
        failed = False
        while not self.stopping.is_set():
            try:
                await asyncio.to_thread(self.service().tick)
                failed = False
            except Exception:
                if not failed:
                    self.publish("agent_team.runner_error", {
                        "notice": "Agent-team coordination paused for this cycle; durable task checkpoints were retained."
                    })
                failed = True
            try:
                await asyncio.wait_for(self.stopping.wait(), timeout=self.interval)
            except asyncio.TimeoutError:
                pass
