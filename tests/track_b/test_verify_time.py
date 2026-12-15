from kb.query.settings import QuerySettings


def test_verification_gets_time_for_more_than_one_wave():
    # Gold-passage traces of five runs: 148 of 219 unchecked gold passages ranked inside the verifier's own
    # 16 x 8 cap, and C18 stopped at the 30 s limit in every run. One concurrent wave of verify calls takes about
    # 30 s on the free provider, so the default must leave room for a second wave.
    assert QuerySettings().verify_min_s >= 60
