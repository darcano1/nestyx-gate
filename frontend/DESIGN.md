# Dashboard design and conventions

For whoever builds the next page. The code is the reference; this file explains the choices the
code cannot show, and what to reach for.

## Character

A tool for people who run infrastructure, often under pressure. Calm, dense, literal.

* **Structure comes from space and hairlines.** No cards around things, no card in a card, no rows
  of statistic tiles, no gradients, no decorative icons. A surface colour is for things that really
  are a different material: code, notices, floating layers.
* **Colour means something.** Petrol is for what can be acted on or is selected. Green, amber and
  red are states and nothing else.
* **Every state has its own shape**, like railway signals, so colour is never the only cue.
* **Words are plain.** Say what happened and what to do next. A button is named after its result
  ("Delete server"), and the dialog it opens uses the same words. No exclamation marks, no emoji.

The mark is an N made of two posts and a barrier arm. While all agents are stopped the arm drops
across the passage and the top bar turns red. Nothing else in the product is a full red surface.

## Tokens

All in `src/index.css`, as CSS variables with a light and a dark value, exposed as Tailwind
colours. The default Tailwind palette is switched off: `bg-blue-500` does not exist.

| Token | Use |
| --- | --- |
| `canvas`, `chrome`, `panel`, `sunken` | page, navigation, controls and dialogs, code and quiet notices |
| `hover`, `line`, `control` | hover surface, hairlines, outlines of controls |
| `ink`, `ink-2`, `ink-3` | text, secondary text, labels and hints |
| `accent`, `accent-hover`, `accent-soft`, `on-accent` | actions, links, selection |
| `ok`, `warn`, `danger` and `-soft` | states and their surfaces |
| `danger-fill`, `danger-fill-hover` | final destructive button, stopped bar; always with white text |

Text pairs are at least 4.5:1 and control outlines at least 3:1 in both themes. `ink-3` is the
lightest text allowed; do not add opacity to text.

**Type.** Atkinson Hyperlegible Next and Mono, self-hosted (OFL). Chosen because `I l 1 | O 0` stay
apart, which matters in fingerprints, addresses and tokens. `text-base` (14 px) is the body;
`text-sm` hints and mono values, `text-md` section titles, `text-lg` steps, `text-xl` the page title.
Machine values (addresses, commands, keys) are always mono, everything else never is.

**Density.** Controls are 32 px high, 44 px on touch screens (`control-height`). Table rows are 44 px.
Radii are small: `rounded-sm` badges, `rounded-md` controls, `rounded-lg` dialogs.

**Motion.** 100 to 200 ms, only to show where something came from. Reduced motion switches it off.

**Widths.** Designed for 360, 768, 1280 and 1600 px. Below 1024 px the navigation is a drawer, below
768 px tables become stacked records, from 1280 px pages may have a second column (`Split`).

## Rules the CSP sets

The gateway serves `script-src 'self'; style-src 'self'; style-src-attr 'unsafe-inline'`.

* No library may inject a `<style>` element. In Radix this rules out `Dialog.Overlay`, `Select`,
  `ScrollArea` and modal menus. Use the components here, which avoid them.
* No inline scripts and no `data:` fonts. The theme is set before the first paint by `public/theme.js`.
* Check new dependencies on the production build, served by the gateway. The dev server has no CSP.

## Components

In `src/components/ui`:

| Component | Use |
| --- | --- |
| `Button`, `IconButton` | `variant` is `primary` (one per view), `secondary`, `quiet`, `danger-outline` (opens a destructive dialog), `danger` (its final click). `busy` while running, `asChild` for links |
| `Field` | Label, hint and error around one control: `<Field label error required>{(props) => <Input {...props} />}</Field>` |
| `Input`, `PasswordInput`, `Textarea`, `Select` | Native controls. `mono` for machine values |
| `Checkbox`, `Switch` | Checkbox inside a form that is saved, Switch for what takes effect at once |
| `MultiSelect`, `TagInput` | Several known options; free short values such as tags or networks |
| `FileText` | Text from a file or the clipboard (keys, configurations) |
| `FormSection`, `FormError` | Part of a long form; the error of the whole form |
| `PageHeader`, `Section`, `Split` | Page frame: title, `meta` state, `actions`, `back`; titled part; two columns |
| `QueryView` | Loading, error with retry and content of a query |
| `EmptyState`, `ErrorState`, `ListSkeleton`, `Skeleton` | When `QueryView` alone is not enough |
| `DataTable`, `RowLink`, `RowControl` | Table and phone list from one column definition; `phone: 'title' / 'corner' / 'hidden'`, `short` for names and times, `show: 'wide'` from 1280 px |
| `Status`, `StatusGlyph`, `Badge`, `Spinner` | A state in words with its shape; an attribute |
| `Notice`, `toast` | Message with a place on the page; result of an action |
| `Dialog`, `ConfirmDialog`, `SidePanel` | Short task; destructive step, `typed` for the worst ones; details beside a list |
| `Dropdown…`, `Popover`, `Tooltip` | Menus and small layers |
| `Tabs`, `LinkTabs` | Views inside a page; views with their own address |
| `KeyValueList`, `Time`, `Duration`, `Elapsed`, `Bytes`, `Mono`, `CodeBlock`, `CopyButton` | Facts and values |

In `src/components`, made of the above:

| Component | Use |
| --- | --- |
| `states.tsx` | `VpnStatus`, `ExecutionStatus`, `ApprovalStatus`, `TestStatus`, `ModeBadge`, `EnvironmentBadge`. Map a new state here, once |
| `executions.tsx` | `ExecutionTable` with details panel, `ExecutionFacts`, `StopExecution`: the base for Jobs and Sessions |
| `credential-dialog.tsx` | `CredentialDialog` generates or imports a key: reuse it on Credentials |
| `server-form`, `host-keys`, `test-connection`, `vpn-import`, `vpn-toggle` | Servers and connections |

## Building a page

Placeholders to replace: `src/pages/{credentials,agents,policies,workflows,sessions,jobs,audit,settings}.tsx`.
Each is routed as `/<name>/*` and may use `<Routes>` for addresses below it. Delete
`components/not-built.tsx` with its last use.

**Read** with `useQuery(queries.agents())` and render through `QueryView`. All reads are in
`src/api/queries.ts`. The first element of a key is the resource name: live events and mutations
invalidate by it. Pages do not poll and do not refresh by hand; `src/api/live.ts` maps events to
resources, so add an action prefix there if a new one appears.

**Buttons** use `useAction({ action, success, refresh, onDone })`. `run` goes into a `ConfirmDialog`,
which stays open on failure; `start` goes into `onClick`. Show `pending` as `busy`. When deleting
from a detail page, return `navigate(...)` from `onDone` and pause its query (see `server-detail.tsx`).

**Forms** use `useForm({ initial, validate, onSubmit, codeFields })`. Spread `form.formProps` on the
form and `form.input('name')` on text controls. After saving, `await invalidate(client, …)`, then a
toast. Checks shared with the backend are in `lib/validate.ts`. Long forms add `useUnsavedGuard`.

**Errors** are always `ApiError`. Show `error.message`: the backend writes it for people. Field
errors land on their fields by themselves; map a code that belongs to a field with `codeFields`.
Decide on `error.code`, never on the text.

**Password confirmation** needs no work. On `confirmation_required` the client asks and repeats the
request. If the person cancels, the promise rejects with `confirmation_cancelled`, which `toast.error`
and `useForm` ignore.

**Roles**: `<Can role="operator">` around actions, `useCan('admin')` for logic. Hide what someone may
never do. On a page they cannot use, say so with `common.adminOnly`.

**Secrets** are write-only. An edit form says that a value is stored and that leaving the field empty
keeps it. A token is shown once, from memory, and never put in the URL, storage or a cache.

**Text** goes through `t('…')`. `en.json` is the source and `it.json` must have the same keys;
`npm run lint` checks both. Keys are `<thing>.<part>`, shared words are in `common`. Plurals use
`_one` and `_other`. Build whole sentences with placeholders, never from pieces. The one exception
to translation is the text of the backend, which is English.

**Dates** come as Unix seconds: use `Time`, `Duration` or `Elapsed`, which know the language.

## Commands

```bash
npm ci
npm run dev         # https://localhost:5173, talks to https://localhost:8443
npm run lint        # ESLint and translations
npm run build       # includes the type check
npm run api:types   # after openapi.json has changed
```

`NESTYX_GATE_DEV_TARGET` points the dev server at another gateway. TypeScript stays on 6.0 until
typescript-eslint supports a newer one. `eslint-plugin-jsx-a11y` does not support ESLint 10 yet, so
check accessibility with axe in a browser.
