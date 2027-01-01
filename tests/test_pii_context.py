"""Personal data known from what is around it: a birth, a card, a street, a row of a table."""

from __future__ import annotations

import time

import pytest

from evokai.gateway import scan
from evokai.guard import context, pii
from evokai.guard.extras import Extras, by_rules, default_types, free_text
from evokai.guard.pii import PII_TYPES
from evokai.guard.written import View


def extras(level: str = "light", **over: object) -> Extras:
    builtin = frozenset(PII_TYPES)
    return Extras(level=level, types=default_types(level), builtin=builtin, **over)  # ty: ignore[invalid-argument-type]


def found(text: str, e: Extras | None = None) -> list[str]:
    """What is covered in a text, as it is written."""
    e = e or extras()
    e.note(text)
    return [text[s.start : s.end] for s in e.spans(text, lambda _t: ([], []))]


@pytest.mark.parametrize(
    ("text", "value"),
    [
        ("nato a Lecce il 3 maggio 1981, residente altrove", "3 maggio 1981"),
        ("nata a Reggio nell'Emilia (RE) il 03/05/1981", "03/05/1981"),
        ("nato a San Giovanni in Persiceto, il 1° marzo 1970", "1° marzo 1970"),
        ("She was born in Stoke on Trent on 9 June 1984.", "9 June 1984"),
        ("born in Boston on June 9, 1984", "June 9, 1984"),
        ("Nella nostra azienda Marco è nato il 03/05/1981", "03/05/1981"),
        ("L'azienda dice che Marco è nato il 03/05/1981", "03/05/1981"),
    ],
)
def test_a_date_of_birth_after_the_place(text: str, value: str) -> None:
    assert value in found(text)


@pytest.mark.parametrize(
    "text",
    [
        "Our team leader born on 14/03/1983",
        "Un socio cooperativa nato il 14/03/1983",
        "Azienda Rossi - dipendente Ada Neri nato il 14/03/1983",
        "Azienda Rossi, Ada Neri, nata il 14/03/1983",
        "il direttore della banca è nato il 14/03/1983",
        "the owner of the company was born on 14/03/1983",
        "Squadra Under 15 - Ada Neri - nata il 14/03/1983",
    ],
)
def test_somebody_of_an_organisation_is_still_somebody(text: str) -> None:
    assert "14/03/1983" in found(text)


@pytest.mark.parametrize(
    "text",
    [
        "L'azienda è nata a Torino il 4 maggio 1998.",
        "La nostra società è nata il 14/03/1983.",
        "Questo progetto nato il 14/03/1983 continua.",
        "The company was born in Dublin on 4 May 1998.",
        "Il treno per Lecce parte il 3 maggio 2027.",
    ],
)
def test_the_date_of_something_else_stays(text: str) -> None:
    assert found(text) == []


@pytest.mark.parametrize(
    ("text", "value"),
    [
        ("Ho pagato con carta, scadenza 09/28", "09/28"),
        ("la mia carta scade 08/2029", "08/2029"),
        ("My card was declined (exp. 10/27)", "10/27"),
        ("Visa, valid thru 01/30", "01/30"),
    ],
)
def test_the_expiry_of_a_card(text: str, value: str) -> None:
    assert found(text) == [value]


@pytest.mark.parametrize(
    "text",
    [
        "Lo yogurt ha scadenza 03/27",
        "Scadenza del progetto: 04/27",
        "la carta d'identità ha scadenza 09/28",
        "carta da parati, scadenza 09/28",
        "The batch expires 09/27",
        "carta, scadenza 13/28",
        "carta, scadenza 09/28/2027",
    ],
)
def test_another_expiry_stays(text: str) -> None:
    assert found(text) == []


@pytest.mark.parametrize(
    ("text", "value"),
    [
        ("abito in via Roma 12, 35121 Padova", "via Roma 12, 35121 Padova"),
        ("Via Verdi 3 - 00185 Roma (RM), citofono 4", "Via Verdi 3 - 00185 Roma (RM)"),
        ("in via Roma 12, 47921 Reggio Emilia. Grazie", "via Roma 12, 47921 Reggio Emilia"),
        ("at 12 Baker Street, London NW1 6XE today", "12 Baker Street, London NW1 6XE"),
        ("to 40 Elm Street, Springfield, IL 62704.", "40 Elm Street, Springfield, IL 62704"),
        ("abito in via Roma 12, Marco lo sa", "via Roma 12"),
        ("abito in via Roma 12, 35121 pezzi", "via Roma 12"),
    ],
)
def test_the_postcode_and_the_town_go_with_the_street(text: str, value: str) -> None:
    assert found(text) == [value]


def test_a_street_is_known_elsewhere_without_its_town() -> None:
    e = extras()
    e.note("abito in via Roma 12, 35121 Padova")
    assert found("consegna: via Roma 12 al mattino", e) == ["via Roma 12"]


@pytest.mark.parametrize(
    ("text", "names"),
    [
        ("nome;cognome\nNora;Bixio\n", ["Nora", "Bixio"]),
        ("| Dipendente | Ore |\n|---|---|\n| Nora Bixio | 12 |", ["Nora Bixio"]),
        ("name,email\nnora bixio,nora@example.com\n", ["nora bixio"]),
        ('{"nome": "Nora Bixio", "telefono": "3401122334"}', ["Nora Bixio"]),
        ('{"employee": "Nora Bixio", "hours": 3}', ["Nora Bixio"]),
        ('{"patient": {"name": "Nora Bixio", "ward": 3}}', ["Nora Bixio"]),
        (
            '{"pazienti": [{"nome": "Nora Bixio"}, {"nome": "Ugo Tosi"}]}',
            ["Nora Bixio", "Ugo Tosi"],
        ),
        ("Nome: Nora Bixio\nTelefono: 333 0001112", ["Nora Bixio"]),
        (
            "| Ora | Sala |\n|---|---|\n| 9 | B |\n\nNome: Nora Bixio\nTelefono: 333 0001112",
            ["Nora Bixio"],
        ),
        (
            'We don\'t know: {"name": "Nora Bixio", "email": "nora@example.com"}',
            ["Nora Bixio"],
        ),
        ("{'name': 'Nora D\\'Amico', 'dob': '1981-05-03'}", ["Nora D\\'Amico", "1981-05-03"]),
        ('{"nome": "Nora Bixio", "email": "nora@example.com", "note": "tagl', ["Nora Bixio"]),
        (
            '{"r": "{\\"nome\\": \\"Nora Bixio\\", \\"cf\\": \\"BXINRO81E43E506X\\"}"}',
            ["Nora Bixio"],
        ),
    ],
)
def test_the_rest_of_the_row_says_the_name_is_somebody_s(text: str, names: list[str]) -> None:
    assert [v for v in found(text) if v in names] == names


@pytest.mark.parametrize(
    "text",
    [
        "nome;prezzo\nLampada Aurora;49,90\n",
        "| Nome | Capitale |\n|---|---|\n| Giorgia | Tbilisi |",
        '{"nome": "Sedia Venezia", "categoria": "Arredo"}',
        '{"name": "Name", "email": "E-mail", "phone": "Phone"}',
        "name,version,email\nJasmine,5.4.0,team@example.com\n",
        '{"cliente": "Ponteverde Costruzioni", "totale": 3}',
        '{"cliente": {"nome": "Officina Tosi", "email": "info@example.com"}}',
        '{"employee": "Employee name"}',
        '{"dipendente": "da assegnare"}',
        "Nome: Ginestra\nStato: in corso",
        '{"nome": "", "email": "nora@example.com"}',
    ],
)
def test_a_product_has_a_name_too(text: str) -> None:
    assert found(text) == []


def test_a_field_the_policy_names_wins() -> None:
    text = '{"nome": "Nora Bixio", "email": "nora@example.com"}'
    assert found(text, extras(declared_fields={"nome": "none"})) == []
    only_streets = Extras(level="light", types=frozenset(["address"]), builtin=frozenset())
    assert found(text, only_streets) == []


@pytest.mark.parametrize(
    ("text", "value", "kind", "hidden"),
    [
        ("il lotto 7782341 scade", "7782341", "identity_document", False),
        ("Ordine n. 3401982 spedito", "3401982", "identity_document", False),
        ("batch 88120347 expires", "88120347", "customer_code", False),
        ("order 555-201-8834 is late", "555-201-8834", "phone", False),
        ("passaporto 7782341 scaduto", "7782341", "identity_document", True),
        ("in ordine, il documento 7782341", "7782341", "identity_document", True),
        ("l'ordine di Nora Bixio", "Nora Bixio", "person_name", True),
    ],
)
def test_the_number_of_an_order_is_not_a_document(
    text: str, value: str, kind: str, hidden: bool
) -> None:
    e = extras("strong")
    at = text.index(value)
    (part,) = free_text(text) or [View(text)]
    e.model_found(text, part, [(at, at + len(value), kind)])
    covered = [text[s.start : s.end] for s in e.spans(text, lambda _t: ([], []))]
    assert (value in covered) is hidden


def test_what_the_model_reads_is_made_whole() -> None:
    e = extras("strong")
    text = "sta a Borgo Vecchio 7, 35121 Padova; log user=nora@example.com ok"
    street, mail = "Borgo Vecchio 7", "user=nora@example.com"
    hits = [
        (text.index(street), text.index(street) + len(street), "address"),
        (text.index(mail), text.index(mail) + len(mail), "email"),
    ]
    e.model_found(text, View(text), hits)
    covered = [text[s.start : s.end] for s in e.spans(text, lambda _t: ([], []))]
    assert covered == ["Borgo Vecchio 7, 35121 Padova", "nora@example.com"]


@pytest.mark.parametrize(
    "seed",
    [
        "nato a Aa ",
        "nato a Aa (",
        "azienda in ",
        "scadenza 01/28 ",
        "1234 ",
        "via Roma 1, 35121 Aa Bb ",
        '{"nome": "Aa Bb", ',
        '[{"name": ',
        "nome: Aa Bb\n",
        "Aa'",
        '"\\',
        '{"a": "\\',
        '{"a": "\\"',
        "ordine n. ",
    ],
)
def test_the_time_grows_with_the_text(seed: str) -> None:
    def seconds(n: int) -> float:
        text = seed * (n // len(seed))
        took = []
        for _ in range(3):  # the best of three: another test may be on the processor
            t0 = time.perf_counter()
            extras().note(text)
            took.append(time.perf_counter() - t0)
        return min(took)

    seconds(1_000)
    small, large = seconds(20_000), seconds(160_000)
    assert large < 0.5 or large < small * 20


def test_an_organisation_with_its_name_is_not_told_from_its_people() -> None:
    # «Azienda Rossi» and «azienda, Rossi» read the same: the date is hidden, the safe mistake.
    assert found("La cooperativa Ponteverde è nata il 3/5/1981.") == ["3/5/1981"]


def test_a_birth_far_from_its_subject_is_somebody_s() -> None:
    assert context.of_somebody("nato il 3", 8)
    assert not context.of_somebody("la società è nata il 3", 21)


def test_the_time_of_a_programs_log_is_not_a_phone() -> None:
    def phones(text: str) -> list[str]:
        return found(text) + [s.value for s in pii.find(text) if s.type == "phone"]

    for day, at in (("0100", "000000.178236"), ("1231", "032512.123456")):
        stamp = f"[1114601:1114601:{day}/{at}"
        assert not phones(f"{stamp}:ERROR:content/zygote.cc:662] Broken pipe"), stamp
    country, number = "39", "3335550123"
    for phone in (f"+{country} {number}", f"00{country}{number}", "02 5550 1234", "06/5550123"):
        assert phones(f"Call {phone} now"), phone


@pytest.mark.parametrize(
    ("text", "hidden"),
    [
        ("la password è stata rifiutata", None),
        ("The password is required, and is stored here", None),
        ("la password è scaduta.", None),
        ("la password è girasole", "girasole"),
        ("the passcode is Wrong-77-door", "Wrong-77-door"),
        ("password: tramonto88", "tramonto88"),
        ("the password is " + "always" + "!2024x", "always" + "!2024x"),
        ("la password è " + "sempre" + ".Forza9", "sempre" + ".Forza9"),
    ],
)
def test_what_is_said_of_a_password_is_not_one(text: str, hidden: str | None) -> None:
    said = [text[s.start : s.end] for s in by_rules(text, {"credential"})]
    assert said == ([hidden] if hidden else [])


def _hidden(text: str, value: str, kind: str, *, code: bool = True, people: str = "") -> bool:
    e = extras("strong")
    e.code = code
    at = text.index(value)
    hits = [(at, at + len(value), kind)]
    if people:
        hits.append((text.index(people), text.index(people) + len(people), "person_name"))
    e.model_found(text, View(text), hits)
    spans = e.spans(text, lambda _t: ([], []))
    return value in [text[s.start : s.end] for s in spans]


RUN = "5" + "4321" * 2 + "07"


@pytest.mark.parametrize(
    "text",
    [
        f"{RUN}\tRelease\tin_progress",
        f"completed\tCI\tmain\t{RUN}\t4m2s",
        f"{RUN}\n{RUN}",
        f"id | status\n{RUN} | open",
        f"id,name,state\n{RUN},Release,ok",
        f'["{RUN}"]',
        RUN,
    ],
)
@pytest.mark.parametrize("kind", ["phone", "identity_document", "customer_code"])
def test_the_id_alone_in_a_cell_of_a_program_is_nobodys(text: str, kind: str) -> None:
    assert not _hidden(text, RUN, kind)
    assert _hidden(text, RUN, kind, code=False)  # in a chat it may be somebody's answer


@pytest.mark.parametrize(
    ("text", "people"),
    [
        (f"name\tphone\nAda\t{RUN}", ""),
        (f"Ada Rossi\nAcme Ltd\n{RUN}", "Ada Rossi"),
        (f"Ada Rossi\t{RUN}", "Ada Rossi"),
        (f"Tel.\n{RUN}", ""),
        (f"ring Ada on {RUN} tonight", ""),
        (f'{{"mobile": "{RUN}"}}', ""),
    ],
)
def test_the_number_of_somebody_named_near_is_hidden(text: str, people: str) -> None:
    assert _hidden(text, RUN, "phone", people=people)


def test_a_number_that_starts_with_0_is_left_to_the_model() -> None:
    assert _hidden("0" + RUN[1:], "0" + RUN[1:], "phone")


@pytest.mark.parametrize("code", [True, False])
def test_the_number_of_a_run_is_nobodys_for_the_model_too(code: bool) -> None:
    assert not _hidden(f"Run {RUN} completed", RUN, "phone", code=code)
    assert not _hidden(f"run id: {RUN}", RUN, "identity_document", code=code)


def _checked(start: str) -> str:
    return next(start + str(d) for d in range(10) if pii.luhn_ok(start + str(d)))


def test_eleven_digits_are_a_vat_number_when_an_office_gave_it_or_a_word_says_so() -> None:
    real, by_chance = _checked("0123456" + "058"), _checked("5432107" + "654")
    found = [
        (f"{real}", True),
        (f"{by_chance}\tRelease", False),
        (f"P.IVA {by_chance}", True),
        (f"VAT number: {by_chance}", True),
        (f"IT{by_chance}", True),
        (f"run {real} failed", False),
    ]
    for text, hidden in found:
        assert bool([s for s in pii.find(text) if s.type == "partita_iva"]) is hidden, text
        assert (scan.find_pii(text).get("partita_iva", 0) > 0) is hidden, text


@pytest.mark.parametrize(
    ("link", "hidden"),
    [
        ("https://github.com/ada-rossi", True),
        ("https://github.com/ada-rossi/", True),
        ("https://github.com/acme/shop", False),
        ("https://github.com/acme/shop/actions/runs/" + RUN, False),
        ("https://www.linkedin.com/in/ada-rossi", True),
    ],
)
def test_a_profile_is_somebodys_and_a_repository_is_not(link: str, hidden: bool) -> None:
    for text in (f"see {link}", f"see {link}, please", f"({link})", f"See {link}. Then", link):
        found = [s.value for s in by_rules(text, {"username"})]
        assert bool(found) is hidden, text
