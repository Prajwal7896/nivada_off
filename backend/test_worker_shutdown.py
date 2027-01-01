import asyncio
import unittest
from unittest.mock import MagicMock, patch

from backend import worker


class WorkerShutdownTests(unittest.IsolatedAsyncioTestCase):
    async def test_preset_stop_event_exits_without_claiming_jobs_and_marks_stopped(self):
        stop_event = asyncio.Event()
        stop_event.set()
        heartbeat = MagicMock()
        claim = MagicMock()

        with (
            patch.object(worker, "update_worker_heartbeat", heartbeat),
            patch.object(worker, "claim_next_job", claim),
        ):
            await worker.run_worker(stop_event=stop_event)

        claim.assert_not_called()
        self.assertEqual(heartbeat.call_args_list[-1].kwargs, {"status": "stopped"})

    async def test_shutdown_signal_drains_in_flight_job_before_stopping(self):
        stop_event = asyncio.Event()
        heartbeat = MagicMock()
        fake_job = {"job_id": 101, "complaint_id": 202}
        claim = MagicMock(side_effect=[fake_job, {"job_id": 102, "complaint_id": 203}])

        def finish_job_and_signal(job):
            stop_event.set()
            return True

        with (
            patch.object(worker, "update_worker_heartbeat", heartbeat),
            patch.object(worker, "claim_next_job", claim),
            patch.object(worker, "process_job", side_effect=finish_job_and_signal) as proc,
        ):
            await worker.run_worker(stop_event=stop_event)

        claim.assert_called_once()
        proc.assert_called_once_with(fake_job)
        self.assertTrue(any(call.kwargs == {"success": True} for call in heartbeat.call_args_list))
        self.assertEqual(heartbeat.call_args_list[-1].kwargs, {"status": "stopped"})

    async def test_cancelled_error_marks_worker_stopped(self):
        heartbeat = MagicMock()

        with (
            patch.object(worker, "update_worker_heartbeat", heartbeat),
            patch.object(worker, "claim_next_job", side_effect=asyncio.CancelledError()),
        ):
            with self.assertRaises(asyncio.CancelledError):
                await worker.run_worker(stop_event=asyncio.Event())

        self.assertEqual(heartbeat.call_args_list[-1].kwargs, {"status": "stopped"})

    def test_register_shutdown_handlers_falls_back_when_loop_signals_unsupported(self):
        stop_event = asyncio.Event()
        fake_loop = MagicMock()
        fake_loop.add_signal_handler.side_effect = NotImplementedError()

        with patch.object(worker.signal, "signal") as set_signal, \
             patch.object(worker.signal, "getsignal", return_value=None):
            cleanup = worker._register_shutdown_handlers(fake_loop, stop_event)
            self.assertGreaterEqual(set_signal.call_count, 1)
            cleanup()


if __name__ == "__main__":
    unittest.main()
