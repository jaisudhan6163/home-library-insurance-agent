from decimal import Decimal, InvalidOperation


def requires_appraisal(
    *,
    rare: bool = False,
    signed: bool = False,
    antiquarian: bool = False,
    amount: Decimal | float | None = None,
    threshold: Decimal | float | None = None,
    is_art: bool = False,
    art_is_print: bool = False,
) -> bool:
    if rare or signed or antiquarian or (is_art and not art_is_print):
        return True
    if amount is None or threshold is None:
        return False
    return Decimal(str(amount)) >= Decimal(str(threshold))


def configured_threshold(value: str | None) -> Decimal:
    if not value:
        raise ValueError("APPRAISAL_THRESHOLD_AMOUNT must be configured.")
    try:
        threshold = Decimal(value)
    except InvalidOperation as error:
        raise ValueError("APPRAISAL_THRESHOLD_AMOUNT must be numeric.") from error
    if not threshold.is_finite() or threshold <= 0:
        raise ValueError("APPRAISAL_THRESHOLD_AMOUNT must be positive and finite.")
    return threshold
