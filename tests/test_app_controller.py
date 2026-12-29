import unittest
from unittest.mock import patch

from app_controller import AutomationController
from booking_config import validate_booking_config
import main


class DeferredThread:
    def __init__(self, *, target, args, daemon):
        self.target = target
        self.args = args
        self.daemon = daemon
        self.started = False

    def start(self):
        self.started = True

    def run(self):
        self.target(*self.args)


class AppControllerTests(unittest.TestCase):
    def setUp(self):
        self.config = validate_booking_config({
            "from": "Dhaka",
            "to": "Chattogram",
            "journey_date": "2027-01-10",
            "booking_open_date": "2027-01-01",
            "booking_open_time": "20:00:00",
            "timezone": "Asia/Dhaka",
            "train_name": "SUBORNO EXPRESS",
            "travel_class": "S_CHAIR",
            "passenger_count": 2,
        })
        self.statuses = []
        self.running_changes = []
        self.threads = []

    def thread_factory(self, **kwargs):
        thread = DeferredThread(**kwargs)
        self.threads.append(thread)
        return thread

    def make_controller(self, runner):
        return AutomationController(
            on_status=self.statuses.append,
            on_running_change=self.running_changes.append,
            workflow_runner=runner,
            thread_factory=self.thread_factory,
        )

    def test_runs_workflow_in_background_and_prevents_duplicate_runs(self):
        received = []

        def workflow(config, *, status_callback):
            received.append(config)
            status_callback("Searching for the exact train...")
            return 0

        controller = self.make_controller(workflow)

        self.assertTrue(controller.start(self.config))
        self.assertFalse(controller.start(self.config))
        self.assertTrue(controller.is_running)
        self.assertEqual(len(self.threads), 1)
        self.assertTrue(self.threads[0].started)
        self.assertTrue(self.threads[0].daemon)

        self.threads[0].run()

        self.assertEqual(received, [self.config])
        self.assertFalse(controller.is_running)
        self.assertEqual(self.running_changes, [True, False])
        self.assertIn("Searching for the exact train...", self.statuses)
        self.assertTrue(any("Workflow completed" in item for item in self.statuses))

    def test_reports_nonzero_workflow_exit_as_failure(self):
        controller = self.make_controller(lambda config, *, status_callback: 1)

        self.assertTrue(controller.start(self.config))
        self.threads[0].run()

        self.assertTrue(any("exit code 1" in item for item in self.statuses))
        self.assertEqual(self.running_changes, [True, False])

    def test_reports_unexpected_workflow_exception(self):
        def workflow(config, *, status_callback):
            raise RuntimeError("mock workflow error")

        controller = self.make_controller(workflow)
        self.assertTrue(controller.start(self.config))

        self.threads[0].run()

        self.assertTrue(
            any("Automation failed: mock workflow error" in item
                for item in self.statuses)
        )
        self.assertFalse(controller.is_running)

    def test_runtime_workflow_passes_config_without_loading_json(self):
        progress = []
        with patch("main._run_scheduled_workflow", return_value=0) as run:
            result = main.run_runtime_workflow(
                self.config,
                status_callback=progress.append,
            )

        self.assertEqual(result, 0)
        run.assert_called_once_with(
            str(main.DEFAULT_CONFIG_PATH),
            confirm=False,
            runtime_config=self.config,
            status_callback=progress.append,
        )


if __name__ == "__main__":
    unittest.main()
