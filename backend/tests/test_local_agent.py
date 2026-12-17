from datetime import date

from app.local_agent import _norm, detect_intent, extract_ranges

B = {"min_date": date(2026, 2, 1), "max_date": date(2026, 2, 11), "samples": 67141}


def q(t):
    return _norm(t)


def test_intents():
    assert detect_intent(q("¿Cuál es el porcentaje de disponibilidad?")) == "availability"
    assert detect_intent(q("¿Qué tiendas presentan más interrupciones?")) == "store_level"
    assert detect_intent(q("¿En qué horarios se presentan más estados offline?")) == "hours"
    assert detect_intent(q("¿Cómo ha evolucionado la disponibilidad?")) == "trend"
    assert detect_intent(q("¿Cuál fue la caída más larga?")) == "longest"
    assert detect_intent(q("Compara la semana 1 vs la semana 2")) == "compare"
    assert detect_intent(q("¿Qué días tuvieron más interrupciones?")) == "ranking"


def test_dates():
    assert extract_ranges(q("¿Qué pasó el 10 de febrero?"), B) == [(date(2026, 2, 10),) * 2]
    assert extract_ranges(q("del 8 al 10 de febrero"), B) == [(date(2026, 2, 8), date(2026, 2, 10))]
    assert extract_ranges(q("Compara del 1 al 5 de feb vs del 6 al 11 de feb"), B) == [
        (date(2026, 2, 1), date(2026, 2, 5)), (date(2026, 2, 6), date(2026, 2, 11))]
    assert extract_ranges(q("la última semana"), B) == [(date(2026, 2, 5), date(2026, 2, 11))]
    assert extract_ranges(q("2026-02-03"), B) == [(date(2026, 2, 3),) * 2]
    assert extract_ranges(q("disponibilidad global"), B) == []
