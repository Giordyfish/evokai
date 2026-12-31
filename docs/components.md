# Interface components

An answer can hold real interface parts: a form, a table to sort, a quote with its totals, a calendar, a shipment on its
way. The agent picks a component and gives its data; the service checks the data and works out what can be computed; the
chat draws it. The model never writes HTML, scripts or styles.

Off by default. Turn it on for an agent, in the console (the agent's page, *Interface components*) or in its definition:

```yaml
client_tools:
  components:
    enabled: true
    groups: [data, forms, business]   # what the agent may open; all nine when left out
    open: [forms]                     # always open: in the instructions, no call to open it
```

The grant `client:components` turns them off for one application ([grants](configuration.md)).

## The fifty

| Group | Components |
|---|---|
| `structure` | `box`, `grid`, `tabs`, `carousel`, `dialog`, `divider`: they hold other components |
| `data` | `table`, `list`, `chart`, `map`, `card`, `status` |
| `forms` | `form`, `text_field`, `long_text`, `single_choice`, `multiple_choice`, `slider`, `date_time`, `button` |
| `media` | `image`, `gallery`, `video`, `audio` |
| `numbers` | `figure`, `indicators`, `goal`, `sparkline`, `traffic_light` |
| `comparisons` | `comparison`, `before_after`, `pros_cons`, `ranking`, `rating` |
| `time` | `steps`, `timeline`, `calendar`, `gantt`, `kanban` |
| `business` | `document`, `customer`, `product`, `order`, `shipment`, `due_dates` |
| `people` | `person`, `org_chart`, `document_preview`, `checklist`, `file_upload` |

`chart` is the same chart an agent already draws with `ui_chart`; the two tools can live together.

## How the agent finds them

The agent has two tools that never change during a conversation, so the prompt cache keeps working: `ui_components`,
whose description is one line per group, and `ui_show`. When a group is useful the agent opens it and reads its full
description. What it opened stays open for the whole conversation, after a reload too, and comes back by itself when the
old messages leave the model's window.

Measured with the `o200k_base` tokenizer, for the instructions of a request:

| | Tokens |
|---|---|
| Nothing open: the two tools | 379 |
| One group, when opened | 130 (`media`) to 550 (`forms`), 341 on average |
| All nine, opened one by one | 3,440 in all |
| All nine always open | 3,181 |

A group that is always open costs its tokens in every request and saves the agent a step. Choose the ones it uses in most
conversations.

## What the service checks

- **The data** against the component's schema: lengths, counts, dates that exist. A wrong field goes back to the model with
  the reason and the right shape. A component that is wrong twice is said in words instead: the person never sees an empty box.
- **The figures**: line amounts, subtotals, discounts, taxes, totals, changes, averages, positions in a ranking
  are computed by the service. What the model wrote in their place is ignored. With
  `chart_from_tools` every figure must also come from a tool's answer in the same turn, like a chart's.
- **Addresses** of links, pictures, films and recordings follow the application's `output.links` policy, like the links in a
  text. One that is not allowed is left out, a button with it; a component that is only that address is refused.
- **What loads by itself** is stricter than what can be opened: a browser asks for a picture without anybody pressing, and an
  address can carry out what the agent knows. Only your page's own site and the domains your application allows (its origins
  and `links.allow` in the [security policy](security.md)) load at once, whatever mode `output.links` is in. In the place of
  any other picture, film or recording there is a box with the site's name, and it loads when the person presses it.
- **Texts** go through the same output controls as the answer, personal data included. A component that repeats the agent's
  instructions (`output.system_prompt`) is refused.
- **Sizes**: 64 KB a component, 40 parts inside one another, three levels.

A button or a form never changes data by itself. What the person fills in or presses is sent as **their message**
(«Book a visit», then one line per field); the agent then calls its tools, and a tool that asks for a
[confirmation](architecture.md) still asks. A «Yes» on a button is never a yes to a confirmation that waits, in voice mode
either (`pressed` in `POST /v1/session/chat`). What was proposed and the person cleared is in the message too («Phone: left
empty»). Once the person has answered, or the conversation has gone on, the form closes, and so do the buttons that speak for
them; links and copies stay.

## In the chat

`<evokai-chat>` draws all of them with your theme, in the conversation's language (dates, numbers and the fields to write
them), for the keyboard and for screen readers, from 320 pixels up.

- A group's code is downloaded the first time one of its components appears. To have everything in one file, or in the
  first download, import the components with the chat:

  ```js
  import '@evokai/evokai-ui'
  import '@evokai/evokai-ui/components'
  ```

- They need no inline style: a page with `style-src 'self'` draws them.
- If a component cannot be drawn (an older client, a file that does not arrive) the person reads the same content in words.
- Three small cards or more in a row share one line to scroll, and long lists in a crowded answer start shorter.
- `map` shows positions, distances and a route on a plain grid. It asks nothing of any outside service. To draw streets,
  replace it with your own map.
- `file_upload` works for an agent that takes [attachments](attachments.md); without them it is not offered.

## Your own

**Replace how one is drawn** with `toolRenderers`, under the name `component_<name>`. The function gets the checked data in
`result`; return `null` to keep the built-in one:

```js
chat.toolRenderers = {
  component_map: ({ result }) => {
    const map = document.createElement('shop-map')
    map.points = result.points
    return map
  },
}
```

**Add a component** of your application in the agent's definition. The agent finds it in the group `app`, the service
checks its data against your schema, and your page draws it the same way (`component_seat_map`):

```yaml
client_tools:
  components:
    enabled: true
    custom:
      - name: seat_map
        description: The free seats of a performance, to choose from.
        parameters:
          type: object
          required: [performance, free]
          properties:
            performance: {type: string}
            free: {type: array, items: {type: string}}
```

A client without a drawing for it shows its data as text. A field that holds an address is checked as one, whatever it is
called. If your drawing loads it by itself (an `<img>`, a map), do so only when it is on your own site or in `load`, beside
`result`; for any other, wait for a press.

## Where there is no page

Every component carries the same content in words, computed figures included. Teams, Slack, e-mail and the other
[channels](features.md) send those words in the component's place. With [AG-UI](ag-ui.md) the component arrives as
`CUSTOM evokai.component`, data and words. The [OpenAI-compatible API](openai-compatible.md), [A2A](a2a.md) and
[server runs](architecture.md) offer no interface tools, charts included: there the agent answers in text.

## The event

```json
{"type": "component", "id": "cmp_toolu_01", "component": "figure",
 "props": {"label": "Sales in December", "value": 41250.5, "previous": 37800, "unit": "EUR", "change": 9.1},
 "text": "Sales in December: 41,250.50 EUR (+9.1%)"}
```

`load`, when there is one, lists the addresses of `props` that may load by themselves (`["https://files.example.com/a.jpg"]`).

The shape follows [A2UI](https://a2ui.org) where it can: a component by name with its properties as data, never code. It
is stored with the answer, so a reloaded conversation shows it in the same place.
