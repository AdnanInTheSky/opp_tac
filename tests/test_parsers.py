"""Self-check for the text parsers (no network, no core needed): python tests/test_parsers.py or pytest."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from classify import bidder_type, is_relevant  # noqa: E402
from deadlines import find_deadline, parse_date  # noqa: E402


def test_bidder_type():
    assert bidder_type("Hiring IC-Endline Evaluation") == "individual"
    assert bidder_type("Gender and Social Specialist", "", "Individual Consultant Selection") == "individual"
    assert bidder_type("Recruitment of a National Consultant for Nutrition Survey") == "individual"
    assert bidder_type("Individual Contractor - M&E Expert") == "individual"
    assert bidder_type("Consultancy Firm to Design and Supervise") == "firm"
    assert bidder_type("Consultancy to Conduct a Gender Desk Review", "", "RFP - Request for proposal") == "firm"
    assert bidder_type("Supply of Printers and Toners") == "firm"
    assert bidder_type("Baseline study on maternal health") == "unknown"


def test_relevance():
    assert not is_relevant("Supply of Printers")
    assert not is_relevant("Construction of school building")
    assert is_relevant("Design and supervision of construction works")
    assert is_relevant("Development of software for repair and maintenance of vehicles")
    assert is_relevant("Supply of Printers", cfg={"enabled": False})
    assert not is_relevant("Baseline survey on WASH", cfg={"include": ["health"]})


def test_deadlines():
    assert find_deadline("Deadline: 18-Dec-26 12:00 PM") == "2026-12-18"
    assert find_deadline("Closing date and time: December 15th, 2026") == "2026-12-15"
    assert find_deadline("Last date of submission 05/01/2027") == "2027-01-05"
    assert find_deadline("Published 10 Dec 2026, applications must be received by 3rd January 2027") == "2027-01-03"
    assert find_deadline("দাখিলের শেষ তারিখ: ২৮ ডিসেম্বর ২০২৬") == "2026-12-28"
    assert find_deadline("Posted 10 Dec 2026") is None  # a date with no deadline word is never taken
    assert parse_date("10-Dec-2026 12:00,") == "2026-12-10"


if __name__ == "__main__":
    test_bidder_type(), test_relevance(), test_deadlines()
    print("ok")
