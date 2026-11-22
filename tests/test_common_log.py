"""finops_common.log: one JSON object per line."""
import json

from finops_common.log import get_logger


def test_json_line_with_component_event_and_fields(capsys):
    log = get_logger("scanner-test").bind(run_id="r1")
    log.info("region_scanned", region="us-east-1", resources=3)
    line = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert line["component"] == "scanner-test"
    assert line["event"] == "region_scanned"
    assert line["level"] == "INFO"
    assert (line["run_id"], line["region"], line["resources"]) == ("r1", "us-east-1", 3)
    assert line["ts"].endswith("Z")


def test_debug_hidden_at_info_level(capsys):
    log = get_logger("scanner-quiet", level="INFO")
    log.debug("noise")
    assert capsys.readouterr().out == ""
