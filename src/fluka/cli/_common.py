from __future__ import annotations

import subprocess
import sys
from collections.abc import Iterator
from contextlib import contextmanager

from fluka.run.simconfig import load_sim, resolve  # noqa: F401


@contextmanager
def cli_errors() -> Iterator[None]:
    """Report expected configuration and runtime errors without hiding code defects."""
    try:
        yield
    except KeyboardInterrupt:
        raise SystemExit(130) from None
    except (OSError, ValueError, RuntimeError, subprocess.CalledProcessError) as error:
        from fluka.queue.service import SubmissionBatchError

        if isinstance(error, SubmissionBatchError):
            from fluka.queue.launch_jobs import log_submission_batch

            log_submission_batch(error)
        else:
            print(error, file=sys.stderr)
        raise SystemExit(1) from error
