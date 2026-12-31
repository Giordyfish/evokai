"""The components an answer can show, in groups the agent opens one at a time.

Each component is a pydantic model: it is the schema the server checks the data against, and the
description the agent reads is generated from it. Nothing here draws: the browser does
(``clients/ui/src/components``), and ``text`` says the same thing in words.

A component whose data is computed (the totals of a document, the change of a sparkline, how late a
due date is) has a ``finish`` function: what the model wrote in those fields is never used.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Annotated, Any, Literal

from pydantic import BeforeValidator, Field, WithJsonSchema, model_validator

from evokai.tools.components import compute
from evokai.tools.components.fields import (
    Action,
    Clock,
    Currency,
    Data,
    Day,
    Fact,
    Line,
    Link,
    Media,
    Name,
    Num,
    Prose,
    Short,
    Status,
    Unit,
    When,
    describe,
)

Amount = Annotated[Num, Field(ge=0)]
Percent = Annotated[Num, Field(ge=0, le=100)]


def _child(v: Any) -> Any:
    if isinstance(v, str):
        return {"component": "text", "props": {"text": v}}
    if not isinstance(v, dict) or not isinstance(v.get("component"), str):
        raise ValueError("a part is a text, or {component, props}")
    props = v.get("props")
    if not isinstance(props, dict):
        props = {k: x for k, x in v.items() if k not in ("component", "id", "props")}
    return {"component": v["component"], "props": props}


Child = Annotated[Any, BeforeValidator(_child), WithJsonSchema({"x": "part"})]
"""A part inside another component: a text, or ``{component, props}``."""
Children = Annotated[list[Child], Field(max_length=12)]


class Text(Data):
    """A plain text: what a part becomes when its own data cannot be shown."""

    text: Prose


# Structure


class Box(Data):
    """A framed text, or parts that belong together."""

    title: Short | None = None
    subtitle: Line | None = None
    text: Prose | None = None
    children: Children = Field(default_factory=list)
    note: Line | None = None

    @model_validator(mode="after")
    def _some(self) -> Box:
        if not (self.title or self.text or self.children):
            raise ValueError("give a title, a text or parts")
        return self


class Grid(Data):
    """2-12 small parts side by side."""

    title: Short | None = None
    subtitle: Line | None = None
    children: Annotated[list[Child], Field(min_length=2, max_length=12)]


class Tab(Data):
    """One view of a component with tabs."""

    label: Short
    text: Prose | None = None
    children: Children = Field(default_factory=list)


class Tabs(Data):
    """2-8 views of one subject, one at a time."""

    title: Short | None = None
    tabs: Annotated[list[Tab], Field(min_length=2, max_length=8)]


class Slide(Data):
    """One card of a carousel."""

    title: Short
    text: Line | None = None
    image: Media | None = None
    value: Num | None = None
    unit: Unit | None = None
    url: Link | None = None


class Carousel(Data):
    """2-12 cards to browse sideways."""

    title: Short | None = None
    items: Annotated[list[Slide], Field(min_length=2, max_length=12)]


class Dialog(Data):
    """A long text behind a button, in a window."""

    title: Short
    subtitle: Line | None = None
    button: Short | None = None
    text: Prose | None = None
    children: Children = Field(default_factory=list)

    @model_validator(mode="after")
    def _some(self) -> Dialog:
        if not (self.text or self.children):
            raise ValueError("give a text or parts")
        return self


class Divider(Data):
    """A line, with a label, between parts of a box."""

    label: Short | None = None


# Data


class Column(Data):
    """A column of a table."""

    key: Name
    label: Short
    type: Literal["text", "number", "date", "status", "change"] = "text"
    unit: Unit | None = None


class Table(Data):
    """Records with the same fields; the person sorts it."""

    title: Short | None = None
    subtitle: Line | None = None
    columns: Annotated[list[Column], Field(min_length=1, max_length=8)]
    rows: Annotated[
        list[dict[str, Any]],
        Field(min_length=1, max_length=100, description="column key to value; empty cell: null"),
    ]
    sort: Name | None = None
    descending: bool = False

    @model_validator(mode="after")
    def _cells(self) -> Table:
        keys = [c.key for c in self.columns]
        if len(set(keys)) != len(keys):
            raise ValueError("two columns have the same key")
        if self.sort is not None and self.sort not in keys:
            raise ValueError(f"sort: no column has the key {self.sort}")
        self.rows = [
            {c.key: compute.cell(row.get(c.key), c.type, n, c.key) for c in self.columns}
            for n, row in enumerate(self.rows, 1)
        ]
        return self


class ListItem(Data):
    """An entry of a list."""

    title: Short
    detail: Line | None = None
    value: Short | None = None
    status: Status | None = None
    url: Link | None = None


class ItemList(Data):
    """Things in order, each with a detail, a value or a state."""

    title: Short | None = None
    subtitle: Line | None = None
    items: Annotated[list[ListItem], Field(min_length=1, max_length=50)]


class Place(Data):
    """A place on a map."""

    label: Short
    lat: Annotated[Num, Field(ge=-90, le=90)]
    lon: Annotated[Num, Field(ge=-180, le=180)]
    detail: Line | None = None
    time: Short | None = None


class Map(Data):
    """Places by coordinates a tool returned, as a route or not."""

    title: Short | None = None
    subtitle: Line | None = None
    points: Annotated[list[Place], Field(min_length=1, max_length=20)]
    route: Annotated[bool, Field(description="join them in this order")] = False


class Card(Data):
    """One thing with its fields and buttons."""

    title: Short
    subtitle: Line | None = None
    status: Status | None = None
    image: Media | None = None
    fields: Annotated[list[Fact], Field(max_length=12)] = Field(default_factory=list)
    actions: Annotated[list[Action], Field(max_length=4)] = Field(default_factory=list)


class StatusItem(Data):
    """A thing and its state."""

    label: Short
    status: Status


class StatusList(Data):
    """The state of several things."""

    title: Short | None = None
    items: Annotated[list[StatusItem], Field(min_length=1, max_length=30)]


# Forms


FieldType = Literal[
    "text", "long_text", "email", "tel", "url", "number", "date", "time", "datetime",
    "choice", "choices", "checkbox",
]  # fmt: skip


class FormField(Data):
    """A field of a form."""

    name: Name
    label: Short
    type: FieldType = "text"
    required: bool = False
    value: Annotated[Any, WithJsonSchema({"x": "as its type"})] = None
    options: Annotated[list[Short], Field(max_length=50)] = Field(default_factory=list)
    min: Annotated[Any, WithJsonSchema({"x": "number, date or time"})] = None
    max: Annotated[Any, WithJsonSchema({"x": "number, date or time"})] = None
    hint: Line | None = None

    @model_validator(mode="after")
    def _fits(self) -> FormField:
        if self.type in {"choice", "choices"} and len(self.options) < 2:
            raise ValueError(f"{self.name}: a choice needs at least 2 options")
        self.value = compute.field_value(self.value, self.type, self.options)
        self.min = compute.bound(self.min, self.type)
        self.max = compute.bound(self.max, self.type)
        return self


class Form(Data):
    """Several fields sent together; fill in what you know."""

    title: Short | None = None
    subtitle: Line | None = None
    fields: Annotated[list[FormField], Field(min_length=1, max_length=20)]
    submit: Short | None = None

    @model_validator(mode="after")
    def _names(self) -> Form:
        names = [f.name for f in self.fields]
        if len(set(names)) != len(names):
            raise ValueError("two fields have the same name")
        return self


class TextField(Data):
    """One short text."""

    label: Short
    type: Literal["text", "email", "tel", "url", "number"] = "text"
    value: Line | None = None
    hint: Line | None = None
    max_length: Annotated[int, Field(ge=1, le=300)] | None = None
    submit: Short | None = None


class LongText(Data):
    """One longer text."""

    label: Short
    value: Prose | None = None
    hint: Line | None = None
    max_length: Annotated[int, Field(ge=1, le=4_000)] | None = None
    submit: Short | None = None


class Option(Data):
    """An option to choose."""

    label: Short
    detail: Line | None = None
    note: Short | None = None


def _option(v: Any) -> Any:
    return {"label": v} if isinstance(v, (str, int, float)) and not isinstance(v, bool) else v


Options = Annotated[list[Annotated[Option, BeforeValidator(_option)]], Field(min_length=2)]


class SingleChoice(Data):
    """One of several options."""

    label: Short
    options: Annotated[Options, Field(max_length=20)]
    value: Short | None = None
    submit: Short | None = None


class MultipleChoice(Data):
    """Some of several options."""

    label: Short
    options: Annotated[Options, Field(max_length=30)]
    values: Annotated[list[Short], Field(max_length=30)] = Field(default_factory=list)
    submit: Short | None = None


class SliderResult(Data):
    """A figure that follows a slider."""

    label: Short
    amount: Num
    apply: Annotated[
        Literal["discount", "increase", "multiply"],
        Field(description="amount less or more the slider's percentage, or times it"),
    ]
    unit: Unit | None = None


class Slider(Data):
    """A number in a range, and what follows from it."""

    label: Short
    min: Num
    max: Num
    step: Annotated[Num, Field(gt=0)] = 1
    value: Num | None = None
    unit: Unit | None = None
    results: Annotated[list[SliderResult], Field(max_length=3)] = Field(default_factory=list)
    submit: Short | None = None

    @model_validator(mode="after")
    def _range(self) -> Slider:
        if self.min >= self.max:
            raise ValueError("min must be less than max")
        if self.value is not None:
            self.value = max(self.min, min(self.max, self.value))
        return self


class Slot(Data):
    """A time that can be picked."""

    time: Clock
    taken: bool = False


def _slot(v: Any) -> Any:
    return {"time": v} if isinstance(v, str) else v


class DateTime(Data):
    """A day, a time or both."""

    label: Short
    type: Literal["date", "time", "datetime"] = "date"
    value: Short | None = None
    min: Day | None = None
    max: Day | None = None
    slots: Annotated[
        list[Annotated[Slot, BeforeValidator(_slot)]],
        Field(max_length=24, description="times to pick beside the day"),
    ] = Field(default_factory=list)
    submit: Short | None = None

    @model_validator(mode="after")
    def _value(self) -> DateTime:
        self.value = compute.field_value(self.value, self.type, [])
        return self


class Buttons(Data):
    """What the person can do with something."""

    title: Short | None = None
    subtitle: Line | None = None
    actions: Annotated[list[Action], Field(min_length=1, max_length=6)]


# Media


class Image(Data):
    """One picture."""

    url: Media
    alt: Line
    caption: Line | None = None


class Photo(Data):
    """A picture of a gallery."""

    url: Media
    alt: Line


class Gallery(Data):
    """2-24 pictures."""

    title: Short | None = None
    images: Annotated[list[Photo], Field(min_length=2, max_length=24)]


class Video(Data):
    """A video with controls."""

    url: Media
    title: Line
    caption: Line | None = None
    poster: Media | None = None


class Audio(Data):
    """A recording, with its transcript."""

    url: Media
    title: Line
    transcript: Prose | None = None


# Numbers


class Figure(Data):
    """One figure and how it changed."""

    label: Short
    value: Num
    unit: Unit | None = None
    previous: Annotated[Num, Field(description="its change is computed")] | None = None
    change: Annotated[Num, Field(description="only if a tool returned it")] | None = None
    change_unit: Annotated[Unit, Field(description="default %")] = "%"
    better: Annotated[
        Literal["up", "down"], Field(description="which way is good news; default up")
    ] = "up"
    note: Line | None = None


class Indicators(Data):
    """2-8 key figures."""

    title: Short | None = None
    subtitle: Line | None = None
    items: Annotated[list[Figure], Field(min_length=2, max_length=8)]


class Goal(Data):
    """How far a figure is from its target."""

    label: Short
    value: Num
    target: Annotated[Num, Field(gt=0)]
    minimum: Annotated[Num, Field(ge=0)] | None = None
    unit: Unit | None = None


class Trend(Data):
    """A line of values."""

    label: Short
    values: Annotated[list[Num], Field(min_length=2, max_length=60)]


class Sparkline(Data):
    """The trend of several things in a small line each."""

    title: Short | None = None
    subtitle: Line | None = None
    unit: Unit | None = None
    items: Annotated[list[Trend], Field(min_length=1, max_length=12)]


class Light(Data):
    """A thing of a traffic light."""

    label: Short
    detail: Line | None = None
    state: Literal["good", "attention", "problem"]
    note: Annotated[Short, Field(description="the state in words")]


class TrafficLight(Data):
    """What is fine and what is not."""

    title: Short | None = None
    items: Annotated[list[Light], Field(min_length=1, max_length=20)]
    actions: Annotated[list[Action], Field(max_length=3)] = Field(default_factory=list)


# Comparisons


class CompareRow(Data):
    """A row of a comparison: one value per column."""

    label: Short
    values: Annotated[list[Line], Field(min_length=2, max_length=4)]
    best: Annotated[Short, Field(description="the column that wins this row")] | None = None


class Comparison(Data):
    """2-4 options row by row, best marked."""

    title: Short | None = None
    subtitle: Line | None = None
    columns: Annotated[list[Short], Field(min_length=2, max_length=4)]
    rows: Annotated[list[CompareRow], Field(min_length=1, max_length=20)]

    @model_validator(mode="after")
    def _square(self) -> Comparison:
        if len(set(self.columns)) != len(self.columns):
            raise ValueError("two columns have the same name")
        for r in self.rows:
            if len(r.values) != len(self.columns):
                raise ValueError(f"{r.label}: give one value per column")
            if r.best is not None and r.best not in self.columns:
                raise ValueError(f"{r.label}: best is not one of the columns")
        return self


class Change(Data):
    """A value before and after."""

    label: Short
    before: Line
    after: Line


class BeforeAfter(Data):
    """What changes, old and new."""

    title: Short | None = None
    changes: Annotated[list[Change], Field(max_length=20)] = Field(default_factory=list)
    before_image: Media | None = None
    after_image: Media | None = None
    alt: Line | None = None
    actions: Annotated[list[Action], Field(max_length=2)] = Field(default_factory=list)

    @model_validator(mode="after")
    def _some(self) -> BeforeAfter:
        if not self.changes and not (self.before_image and self.after_image):
            raise ValueError("give changes, or both images")
        return self


class ProsCons(Data):
    """Reasons for and against."""

    title: Short | None = None
    pros: Annotated[list[Line], Field(min_length=1, max_length=10)]
    cons: Annotated[list[Line], Field(min_length=1, max_length=10)]


class Measure(Data):
    """What a ranking is made by."""

    label: Short
    unit: Unit | None = None


class Ranked(Data):
    """An entry of a ranking: one value per measure."""

    label: Short
    values: Annotated[list[Num], Field(min_length=1, max_length=4)]


class Ranking(Data):
    """Who comes first, by one or more measures."""

    title: Short | None = None
    measures: Annotated[
        list[Measure], Field(min_length=1, max_length=4, description="the person picks one")
    ]
    items: Annotated[list[Ranked], Field(min_length=2, max_length=20)]

    @model_validator(mode="after")
    def _square(self) -> Ranking:
        for i in self.items:
            if len(i.values) != len(self.measures):
                raise ValueError(f"{i.label}: give one value per measure")
        return self


class Stars(Data):
    """How many people gave a number of stars."""

    stars: Annotated[int, Field(ge=1, le=5)]
    count: Annotated[int, Field(ge=0)]


class Rating(Data):
    """Stars given, and the person's vote."""

    title: Short | None = None
    average: Annotated[Num, Field(ge=0, le=5)] | None = None
    count: Annotated[int, Field(ge=0)] | None = None
    distribution: Annotated[list[Stars], Field(max_length=5)] = Field(default_factory=list)
    ask: Annotated[Short, Field(description="asks the person for a vote")] | None = None

    @model_validator(mode="after")
    def _some(self) -> Rating:
        stars = [d.stars for d in self.distribution]
        if len(set(stars)) != len(stars):
            raise ValueError("distribution: the same number of stars twice")
        if self.average is None and not self.distribution and not self.ask:
            raise ValueError("give an average, a distribution or ask")
        return self


# Time and processes


class Step(Data):
    """A step of a process."""

    label: Short
    note: Line | None = None
    state: Literal["done", "current", "todo"] = "todo"


class Steps(Data):
    """A process and where it is."""

    title: Short | None = None
    steps: Annotated[list[Step], Field(min_length=2, max_length=12)]


class Happening(Data):
    """Something that happened."""

    when: When
    title: Short
    detail: Line | None = None


class Timeline(Data):
    """What happened, latest first."""

    title: Short | None = None
    events: Annotated[list[Happening], Field(min_length=1, max_length=30)]


class Appointment(Data):
    """Something on a day."""

    date: Day
    title: Short
    time: Short | None = None
    detail: Line | None = None


class Calendar(Data):
    """Appointments by day."""

    title: Short | None = None
    events: Annotated[list[Appointment], Field(min_length=1, max_length=60)]


class Task(Data):
    """A task, or a milestone when it starts and ends on one day."""

    label: Short
    start: Day
    end: Annotated[Day, Field(description="same as start for a milestone")]
    progress: Percent | None = None
    important: bool = False
    note: Line | None = None

    @model_validator(mode="after")
    def _order(self) -> Task:
        if self.end < self.start:
            raise ValueError(f"{self.label}: end is before start")
        return self


class Gantt(Data):
    """Tasks over weeks."""

    title: Short | None = None
    subtitle: Line | None = None
    tasks: Annotated[list[Task], Field(min_length=1, max_length=30)]


class KanbanCard(Data):
    """A card of a kanban."""

    title: Short
    detail: Line | None = None
    value: Short | None = None


class KanbanColumn(Data):
    """A column of a kanban."""

    title: Short
    cards: Annotated[list[KanbanCard], Field(max_length=30)] = Field(default_factory=list)


class Kanban(Data):
    """Work by column."""

    title: Short | None = None
    columns: Annotated[list[KanbanColumn], Field(min_length=2, max_length=6)]
    movable: Annotated[bool, Field(description="the person may move cards and send the moves")] = (
        False
    )

    @model_validator(mode="after")
    def _names(self) -> Kanban:
        names = [c.title for c in self.columns]
        if len(set(names)) != len(names):
            raise ValueError("two columns have the same title")
        return self


# Business


class DocumentLine(Data):
    """A line of a document."""

    description: Line
    detail: Line | None = None
    quantity: Amount = 1
    unit: Unit | None = None
    unit_price: Num
    discount_percent: Percent | None = None
    tax_percent: Percent | None = None


class Document(Data):
    """An order, a quote or an invoice; amounts and totals are computed for you."""

    title: Short
    subtitle: Line | None = None
    currency: Currency
    lines: Annotated[list[DocumentLine], Field(min_length=1, max_length=100)]
    discount_percent: Percent | None = None
    shipping: Amount | None = None
    tax_percent: Annotated[Percent, Field(description="of the lines without their own")] | None = (
        None
    )
    tax_name: Annotated[Short, Field(description="VAT, IVA...")] | None = None
    notes: Line | None = None


class Customer(Data):
    """A customer."""

    name: Short
    subtitle: Line | None = None
    fields: Annotated[list[Fact], Field(max_length=12)] = Field(default_factory=list)
    last_order: Short | None = None
    status: Annotated[Status, Field(description="of the last order")] | None = None
    actions: Annotated[list[Action], Field(max_length=4)] = Field(default_factory=list)


class Quantity(Data):
    """How many, and the most there can be."""

    value: Annotated[int, Field(ge=1)] = 1
    max: Annotated[int, Field(ge=1, le=1_000_000)] | None = None

    @model_validator(mode="after")
    def _within(self) -> Quantity:
        if self.max is not None:
            self.value = min(self.value, self.max)
        return self


class Variants(Data):
    """The variants of a product."""

    label: Short
    options: Annotated[list[Short], Field(min_length=2, max_length=12)]


class Product(Data):
    """A product, to choose a variant and a quantity."""

    name: Short
    detail: Line | None = None
    image: Media | None = None
    price: Amount | None = None
    currency: Currency | None = None
    variants: Variants | None = None
    quantity: Quantity | None = None
    submit: Annotated[Short, Field(description="a button to ask for it")] | None = None

    @model_validator(mode="after")
    def _price(self) -> Product:
        if self.price is not None and self.currency is None:
            raise ValueError("a price needs its currency")
        return self


class Order(Data):
    """An order in short."""

    number: Short
    subtitle: Line | None = None
    status: Status | None = None
    summary: Annotated[Line, Field(description="e.g. 3 items, 268 pieces")] | None = None
    total: Num | None = None
    currency: Currency | None = None
    images: Annotated[list[Media], Field(max_length=4)] = Field(default_factory=list)
    fields: Annotated[list[Fact], Field(max_length=12)] = Field(default_factory=list)
    actions: Annotated[list[Action], Field(max_length=4)] = Field(default_factory=list)

    @model_validator(mode="after")
    def _total(self) -> Order:
        if self.total is not None and self.currency is None:
            raise ValueError("a total needs its currency")
        return self


class Shipment(Data):
    """Where a delivery is."""

    title: Short
    subtitle: Line | None = None
    status: Status | None = None
    steps: Annotated[list[Step], Field(min_length=2, max_length=6)]
    arrival: Annotated[Line, Field(description="when it is expected, in words")] | None = None
    actions: Annotated[list[Action], Field(max_length=3)] = Field(default_factory=list)


class Due(Data):
    """An amount and its date."""

    date: Day
    title: Short
    detail: Short | None = None
    amount: Num
    action: Annotated[Short, Field(description="a button on it")] | None = None


class DueDates(Data):
    """Amounts to collect or pay; overdue and totals are computed for you."""

    title: Short | None = None
    currency: Currency
    items: Annotated[list[Due], Field(min_length=1, max_length=50)]


# People and files


class Person(Data):
    """A person and how to reach them."""

    name: Short
    role: Short | None = None
    status: Status | None = None
    until: Short | None = None
    fields: Annotated[list[Fact], Field(max_length=12)] = Field(default_factory=list)
    actions: Annotated[list[Action], Field(max_length=4)] = Field(default_factory=list)


class Member(Data):
    """Someone and the people who report to them."""

    name: Short
    role: Short | None = None
    team: Annotated[list[Member], Field(max_length=30)] = Field(default_factory=list)


class OrgChart(Data):
    """Who reports to whom."""

    title: Short | None = None
    top: Member

    @model_validator(mode="after")
    def _size(self) -> OrgChart:
        def count(x: Member, depth: int) -> int:
            if depth > 6:
                raise ValueError("at most 6 levels")
            return 1 + sum(count(y, depth + 1) for y in x.team)

        if count(self.top, 1) > 80:
            raise ValueError("at most 80 people")
        return self


class Page(Data):
    """A page of a document."""

    title: Short | None = None
    text: Prose


class DocumentPreview(Data):
    """The pages of a document as text."""

    name: Short
    info: Line | None = None
    url: Link | None = None
    pages: Annotated[list[Page], Field(min_length=1, max_length=10)]


class Check(Data):
    """A thing to do."""

    label: Short
    detail: Short | None = None
    done: bool = False


class Checklist(Data):
    """Things to do, ticked or not."""

    title: Short | None = None
    items: Annotated[list[Check], Field(min_length=1, max_length=40)]
    submit: Annotated[Short, Field(description="lets the person tick items and send them")] | (
        None
    ) = None


class FileUpload(Data):
    """Asks the person for files."""

    label: Short
    hint: Line | None = None
    submit: Short | None = None


@dataclass(frozen=True)
class Component:
    """One component: what the agent reads about it and the model that checks its data."""

    name: str
    group: str
    model: type[Data] | None
    use: str
    finish: Callable[[dict[str, Any], compute.Now], dict[str, Any]] | None = None

    @property
    def shape(self) -> str:
        """Its data in one line.

        Returns:
            The shape, generated from the model.
        """
        return describe(self.model) if self.model is not None else CHART_SHAPE


@dataclass(frozen=True)
class Group:
    """A group of components, opened as a whole."""

    name: str
    use: str


GROUPS: tuple[Group, ...] = (
    Group("structure", "box, grid, tabs, carousel, dialog, divider: hold other components"),
    Group("data", "table, list, chart, map, card with fields, states"),
    Group("forms", "a form, text, choices, slider, date and time, buttons: the person fills in"),
    Group("media", "image, gallery, video, audio"),
    Group("numbers", "one figure with its change, key figures, goal, small trends, traffic light"),
    Group("comparisons", "side by side, before and after, pros and cons, ranking, stars"),
    Group("time", "steps, timeline, calendar, Gantt, kanban"),
    Group("business", "document with lines and totals, customer, product, order, shipment, dues"),
    Group("people", "person, organisation chart, document pages, checklist, file upload"),
)
GROUP_NAMES = tuple(g.name for g in GROUPS)

CHART_SHAPE = (
    "{type: bar|column|line|area|donut|stacked, title: text, subtitle?: text, unit?: eur|count|"
    "pct|ms, points: [{label: text, value: number}](max 24), highlight?: label, name?: text, "
    "compare?: {name: text, points: [{label: text, value: number}]}}"
)

_ALL = (
    Component("box", "structure", Box, "a framed text, or parts that belong together"),
    Component("grid", "structure", Grid, "2-12 small parts side by side"),
    Component("tabs", "structure", Tabs, "2-8 views of one subject, one at a time"),
    Component("carousel", "structure", Carousel, "2-12 cards to browse sideways"),
    Component("dialog", "structure", Dialog, "a long text behind a button, in a window"),
    Component("divider", "structure", Divider, "a line, with a label, between parts of a box"),
    Component("table", "data", Table, "records with the same fields; the person sorts it"),
    Component("list", "data", ItemList, "things in order, each with a detail, a value or a state"),
    Component("chart", "data", None, "a trend, a comparison or shares"),
    Component("map", "data", Map, "places by coordinates a tool returned, as a route or not"),
    Component("card", "data", Card, "one thing with its fields and buttons"),
    Component("status", "data", StatusList, "the state of several things"),
    Component("form", "forms", Form, "several fields sent together; fill in what you know"),
    Component("text_field", "forms", TextField, "one short text"),
    Component("long_text", "forms", LongText, "one longer text"),
    Component("single_choice", "forms", SingleChoice, "one of several options"),
    Component("multiple_choice", "forms", MultipleChoice, "some of several options"),
    Component("slider", "forms", Slider, "a number in a range, and what follows from it"),
    Component("date_time", "forms", DateTime, "a day, a time or both"),
    Component("button", "forms", Buttons, "what the person can do with something"),
    Component("image", "media", Image, "one picture"),
    Component("gallery", "media", Gallery, "2-24 pictures"),
    Component("video", "media", Video, "a video with controls"),
    Component("audio", "media", Audio, "a recording, with its transcript"),
    Component("figure", "numbers", Figure, "one figure and how it changed", compute.figure),
    Component("indicators", "numbers", Indicators, "2-8 key figures", compute.indicators),
    Component("goal", "numbers", Goal, "how far a figure is from its target"),
    Component(
        "sparkline",
        "numbers",
        Sparkline,
        "the trend of several things in a small line each",
        compute.sparkline,
    ),
    Component("traffic_light", "numbers", TrafficLight, "what is fine and what is not"),
    Component("comparison", "comparisons", Comparison, "2-4 options row by row, best marked"),
    Component("before_after", "comparisons", BeforeAfter, "what changes, old and new"),
    Component("pros_cons", "comparisons", ProsCons, "reasons for and against"),
    Component("ranking", "comparisons", Ranking, "who comes first, by one or more measures"),
    Component(
        "rating", "comparisons", Rating, "stars given, and the person's vote", compute.rating
    ),
    Component("steps", "time", Steps, "a process and where it is"),
    Component("timeline", "time", Timeline, "what happened, latest first", compute.timeline),
    Component("calendar", "time", Calendar, "appointments by day"),
    Component("gantt", "time", Gantt, "tasks over weeks"),
    Component("kanban", "time", Kanban, "work by column"),
    Component(
        "document",
        "business",
        Document,
        "an order, a quote or an invoice; amounts and totals are computed for you",
        compute.document,
    ),
    Component("customer", "business", Customer, "a customer"),
    Component("product", "business", Product, "a product, to choose a variant and a quantity"),
    Component("order", "business", Order, "an order in short"),
    Component("shipment", "business", Shipment, "where a delivery is"),
    Component(
        "due_dates",
        "business",
        DueDates,
        "amounts to collect or pay; overdue and totals are computed for you",
        compute.due_dates,
    ),
    Component("person", "people", Person, "a person and how to reach them"),
    Component("org_chart", "people", OrgChart, "who reports to whom"),
    Component("document_preview", "people", DocumentPreview, "the pages of a document as text"),
    Component("checklist", "people", Checklist, "things to do, ticked or not"),
    Component("file_upload", "people", FileUpload, "asks the person for files"),
)
COMPONENTS: dict[str, Component] = {c.name: c for c in _ALL}

NOTES = {
    "forms": (
        "What the person sends comes as their next message: do not answer for them. To change "
        "data call the tool for it, which asks for their confirmation by itself."
    ),
    "media": "Only addresses a tool returned; one the application does not allow is left out.",
    "business": "Never write totals yourself in the answer: read them in the result.",
}
"""What a group's description adds for the agent."""

LEGEND = {
    "fact": "{label: text, value: text}",
    "status": "text or {label: text, tone?: neutral|good|attention|problem|progress}",
    "action": (
        "{label: text, url?: link, copy_text?: text, style?: plain|primary|danger} (without url "
        "or copy_text the label is sent as the person's message)"
    ),
    "part": "text or {component, props}",
    "unit": "an ISO currency, % or a word",
}
"""The shapes the descriptions name instead of writing them every time."""
VALUES = "Dates YYYY-MM-DD, numbers plain."

ANSWERED = frozenset({
    "form", "text_field", "long_text", "single_choice", "multiple_choice", "slider", "date_time",
    "button", "file_upload",
})  # fmt: skip
"""Components the person answers with a message."""
