# Schema: allowed values on a card

| Field | Values |
|---|---|
| `type` | `object`, `process` |
| `cluster` (objects) | `drawings`, `bom`, `part-pdfs`, `verdicts`; same as the folder |
| `universe` (objects) | `live`, `leftover` |
| `status` | `draft` (not checked), `verified` (cited source was read) |
| `entity` (objects) | the one file that owns it |
| `description` | one line; shown in the index |
| `consumes`, `produces` (processes) | relative paths to object cards |

Words used under "Connected to": **owns**, **owned-by**, **joins**, **looks-like-but-is-not**.
"If you change this" always has **Hits** and **Does not hit**.
