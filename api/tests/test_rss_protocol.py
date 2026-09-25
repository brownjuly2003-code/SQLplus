import os

import psutil


def test_rss_counter_is_available() -> None:
    rss = psutil.Process(os.getpid()).memory_info().rss

    assert isinstance(rss, int)
    assert rss > 0
