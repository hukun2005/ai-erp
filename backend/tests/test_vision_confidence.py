from app.services.vision import _item_confidence


def _base(**overrides):
    values = dict(
        line_no=1,
        raw={},
        name="冷轧钢板",
        sku="RM-1001",
        raw_quantity=4,
        raw_price=42,
        derived_quantity=False,
        derived_price=False,
        candidates=[{"score": 95}],
        best={"score": 95},
        uncertain_tokens=[],
    )
    values.update(overrides)
    return _item_confidence(**values)


def test_confidence_high_when_matched_and_fields_present():
    result = _base()
    assert result["product_match"] == 95.0
    assert result["fields"] == {"name": 95, "quantity": 95, "unit_price": 95}
    assert result["overall"] == 95
    assert result["uncertain_fields"] == []
    assert result["basis"] == "heuristic_v1"


def test_confidence_low_when_model_marks_quantity_uncertain():
    result = _base(uncertain_tokens=["items[0].quantity"])
    assert result["uncertain_fields"] == ["quantity"]
    assert result["fields"]["quantity"] == 44
    assert result["overall"] == 55


def test_confidence_low_when_no_product_candidate():
    result = _base(candidates=[], best=None)
    assert result["product_match"] == 0.0
    assert result["overall"] == 50
    assert result["overall"] < 60


def test_confidence_distinguishes_derived_price_and_missing_price():
    derived = _base(raw_price=0, derived_price=True)
    missing = _base(raw_price=0, derived_price=False)
    assert derived["fields"]["unit_price"] == 70
    assert missing["fields"]["unit_price"] == 45
    assert derived["overall"] > missing["overall"]
