"""Background-thread bridge between the desktop UI and railway workflow."""

from collections.abc import Callable
from threading import Lock, Thread

from booking_config import BookingConfig
from main import run_runtime_workflow


WorkflowRunner = Callable[..., int]
ThreadFactory = Callable[..., Thread]


class AutomationController:
    def __init__(
        self,
        *,
        on_status: Callable[[str], None],
        on_running_change: Callable[[bool], None],
        workflow_runner: WorkflowRunner = run_runtime_workflow,
        thread_factory: ThreadFactory = Thread,
    ) -> None:
        self._on_status = on_status
        self._on_running_change = on_running_change
        self._workflow_runner = workflow_runner
        self._thread_factory = thread_factory
        self._lock = Lock()
        self._running = False

    @property
    def is_running(self) -> bool:
        with self._lock:
            return self._running

    def start(self, config: BookingConfig) -> bool:
        with self._lock:
            already_running = self._running
            if not already_running:
                self._running = True

        if already_running:
            self._on_status("An automation run is already in progress.")
            return False

        self._on_running_change(True)
        self._on_status("Starting railway workflow...")
        try:
            worker = self._thread_factory(
                target=self._run,
                args=(config,),
                daemon=True,
            )
            worker.start()
        except Exception as error:
            with self._lock:
                self._running = False
            self._on_status(f"Automation failed to start: {error}")
            self._on_running_change(False)
            return False
        return True

    def _run(self, config: BookingConfig) -> None:
        latest_status = ""

        def report(message: str) -> None:
            nonlocal latest_status
            latest_status = message
            self._on_status(message)

        try:
            result = self._workflow_runner(
                config,
                status_callback=report,
            )
        except Exception as error:
            self._on_status(f"Automation failed: {error}")
        else:
            if result == 0:
                self._on_status(
                    "Workflow completed. Login/CAPTCHA and final confirmation, "
                    "OTP, and payment remain manual."
                )
            else:
                detail = (
                    f" Latest workflow status: {latest_status}"
                    if latest_status
                    else ""
                )
                self._on_status(
                    f"Workflow failed with exit code {result}.{detail}"
                )
        finally:
            with self._lock:
                self._running = False
            self._on_running_change(False)
