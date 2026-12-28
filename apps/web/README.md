# dbsay web: planned changes

What to change in the dashboard, and in what order: the UI, the index page, and new features that also need API work. `TRACKER.md`, phase W, says what is built.

## Goal

Someone should like the app the first time they open it. The reference is the Supabase dashboard: how it is laid out, and how it responds when the mouse moves over things. We borrow the ideas, not the logo, the exact colours or the artwork.

What to take from it:

- A dark, quiet interface with one accent colour, used only for the main action and the current place.
- A narrow icon sidebar that opens to show labels on hover.
- Thin borders that brighten on hover, instead of heavy shadows.
- Tables and SQL that feel like a database tool: dense rows, monospace values, copy buttons.
- A command menu on Ctrl+K / Cmd+K.
- Loading and empty screens that look designed.

## Where the UI is today

- Light theme only, in shadcn/ui's neutral greys (`src/index.css`). There is no accent colour.
- Text links across the top (`src/components/AppShell.tsx`), no icons. The page is capped at `max-w-6xl`, which is narrow for query results.
- Hover styles exist only on buttons, the inactive main navigation links and connection names. Table rows, connection tabs, approval filters and schema rows don't react.
- SQL is plain text: no highlighting, no copy button.
- Loading is the word "Loading…" or nothing. Empty lists are one grey sentence.
- Usage is four numbers and a table, with no chart.
- There is no public index page. `/` is the Connections list, and a visitor who isn't signed in goes to a bare sign-in form. Nothing in the app mentions the SDK.

## Playful, not only tidy

Asked for on 28 Dec 2026: people should enjoy being in the app, not just get their answer.

- [x] A mascot: a small database with a face. Its eyes follow the mouse, it wobbles while a question runs, and it stands in empty screens. Decoration only; what it reacts to is always said in words too.
- [x] A home page that greets people and takes a question straight away.
- [x] Each connection has its own colour. Cards lift and glow under the mouse.
- [x] Changing theme spreads the new one from the switch. Marking an answer right sets off a small burst.
- [ ] The mascot reacts to the result: happy with an answer, puzzled by a question it can't answer.
- [ ] Numbers count up, charts draw themselves in, dashboard cards settle when dropped.
- [ ] Small surprises for firsts: first database connected, first dashboard.

Limits: no burst, joke or bounce near a write approval, a safety warning or an error that needs action. All movement stops under reduced motion. Nothing makes someone wait for an animation.

## Changes for every page

### Look

- [ ] Dark and light themes, dark by default, with a switch that remembers the choice.
- [ ] One accent colour, plus success, warning and danger colours, as CSS variables in `src/index.css`. Replace the hard-coded `amber-300` borders with the warning colour.
- [ ] Three surface levels: page, panel, and raised (menus, dialogs).
- [ ] One sans font for text and one monospace font for SQL, column names and ids.
- [ ] An icon for each section and common action.

### Layout

- [ ] Replace the top links with a left sidebar: icons only, labels on hover or keyboard focus, and a way to pin it open. On a phone it becomes a drawer.
- [ ] A thin top bar: current connection with a switcher, search (Ctrl+K), theme switch, account menu.
- [ ] Full width for answers and tables; a narrower column for forms.

### Hover and motion

| Element | On hover | Other states |
| --- | --- | --- |
| Sidebar | Opens to show labels, without pushing the page | Current section has the accent colour |
| Connection card | Border brightens, background lifts one level, arrow slides in | The whole card is clickable |
| Table row | Background tint; row actions appear | Actions also appear on keyboard focus |
| Result cell | Copy button appears | Shows "Copied" after a click |
| SQL block | Copy button appears | Always visible on touch screens |
| Tabs and filters | Text brightens | Underline slides to the selected tab |
| Buttons | Colour shift | Slight press on click; spinner while working |
| Icon-only button | Tooltip with name and shortcut | Same tooltip on focus |
| Suggested question | Border takes the accent colour | Click asks it |
| Foreign key column | Highlights the table it points to | Click goes to that table |

- [ ] Hover changes take 100 to 150 ms; menus and dialogs 150 to 200 ms. Nothing loops except loading indicators and the mascot, which breathes and blinks.
- [ ] Turn movement off when the system asks for reduced motion.
- [ ] Nothing is reachable by hover alone. Keyboard and touch users get the same actions.

### Feedback

- [ ] Placeholder shapes while a page loads, matching what will appear.
- [ ] Empty screens that say what goes there and offer the next action.
- [ ] Short notifications for saved, copied and failed actions. Errors that need action stay on the page.

## Index page

A public page that explains dbsay before asking anyone to sign in. Sections, in order:

- [ ] Top bar: name, links to the docs and GitHub, theme switch, sign in.
- [ ] Opening: one line on what dbsay does, a short sentence under it, and two buttons: "Sign in with GitHub" and "Use the SDK". The public demo says "Try the demo" on the first.
- [ ] A worked example beside or below it: a Pagila question, the tables found, the SQL, then the rows. Visitors can pick between a few questions. The answers are recorded, so the page needs no model call.
- [ ] How it works, in four steps: connect, read the schema, ask, check the SQL and rows.
- [ ] Features as cards that respond to hover: follow-up questions, clarifying questions, glossary and verified queries, writes with preview and approval, roles and table permissions, audit log and traces.
- [ ] Dashboards get their own section here, with a live sample to hover over, once they work.
- [ ] Safety: select-only role, every query checked by the guard, rows never sent to the model, personal data never sampled, writes only after approval.
- [ ] Supported databases: PostgreSQL and MySQL. MongoDB is not listed until it works.
- [ ] Last section, the Python SDK: open source under Apache-2.0, `pip install "dbsay[cli]"` with a copy button, the short example from the root README in Python and shell tabs, and links to the quickstart and GitHub. Say that 0.1.0 is an alpha and needs Python 3.12 or later.
- [ ] Footer: docs, GitHub, security policy, licence.

Every claim on the page must match the root README. No accuracy figure for the full pipeline until it has been measured.

## Easier to use

Changes to how the features work for people, beyond how they look. This list is a first proposal, to be cut or extended.

- [ ] First run: a short checklist (connect a database, read the schema, ask a question) that shows what is left.
- [ ] After connecting, go straight to reading the schema, then to Ask with suggested questions for that database. Today suggestions exist only for the sample.
- [ ] Plain wording. "Read credential" and "ingestion" get a one-line explanation where they appear.
- [ ] Show the answer first. Put the steps, assumptions and trace behind a "How this was answered" section. Warnings stay in view.
- [ ] Edit a question and ask it again without retyping it.
- [ ] Approve a change from the conversation that proposed it, as well as on Approvals, with the same preview.
- [ ] Show the number of changes waiting for approval in the sidebar.
- [ ] Errors say what happened and offer the next step as a button, such as "Try again" or "Read the schema".
- [ ] Hide or explain what a member can't use, instead of opening a page that says "Only admins see usage".

## New features

### SQL editor

People can write and run their own SQL on the connected database.

Today: the API has no endpoint that takes SQL from a person. The guard and the read path it needs already exist.

- [ ] A "SQL" tab on each connection, beside Ask.
- [ ] Editor with highlighting, line numbers, and completion for the tables and columns this person may read.
- [ ] Run button and Ctrl+Enter; run only the selected text when there is a selection; a Stop button.
- [ ] Results in the same table as Ask, with copy, CSV download and charts.
- [ ] Table list at the side: click a name to insert it.
- [ ] "Open in SQL editor" on every answer, and "Ask AI to explain or fix this" in the editor. That sends the SQL and the scrubbed error, never the rows.
- [ ] Query history and saved queries, private to each person.
- [ ] API: an endpoint that runs one statement through the guard with the read credential, the caller's table permissions, the row cap, the time limit, rate limits and an audit entry. A refused query shows the guard's reason.
- [ ] Read-only in the first version. Writes typed by hand would have to go through the same preview and approval as the model's, and come later if wanted.

### AI service, with or without your own key

Nobody needs a model key to use the app. Questions go to our AI service by default, within the workspace's daily limits.

Today: this is how it works already. The server holds one key for everyone, and a workspace can't add its own.

- [ ] Say it in the app: "AI included, no key needed", on the index page and at first run, with today's remaining questions on the Ask page.
- [ ] Optional: an admin can add the workspace's own key in Settings, test it, and remove it to go back to our service.
- [ ] API for that: store the key encrypted like database credentials, never return it after saving, and choose the model client per workspace. If people can enter their own provider address, it goes through the egress guard.
- [ ] If the workspace's own key fails, show the error. Don't switch to our service silently, because that changes who sees the question.
- [ ] The SQL editor works without any AI.

### Conversations

Ask works like a chat: each question belongs to a thread, and a follow-up such as "and by month?" uses what came before.

Today: follow-ups already work while the page is open. The API keeps each thread and rewrites a follow-up into a full question. But the page forgets the thread on reload or on leaving the tab, there is no list of past threads, and only answered questions are remembered.

- [ ] Chat layout: questions on one side, answers on the other, the question box fixed at the bottom.
- [ ] Thread list at the side: new, open, rename, delete, search. Each thread belongs to one connection and one person.
- [ ] The thread id goes in the address, so a reload or a bookmark opens the same thread.
- [ ] Reopened threads show the questions and SQL, with a "Run again" button for the rows. The API doesn't store rows, and that stays so.
- [ ] Show how a follow-up was understood ("Understood as: ..."), so a wrong reading is easy to spot and correct.
- [ ] Keep clarifying questions and refusals in the thread too, so a reply to one makes sense later.
- [ ] Say when a thread is longer than the model's memory. The API loads the last 10 answered questions and the rewrite reads 6.
- [ ] Follow-ups about the result itself ("why is the third one so high?") need care: the model never sees rows, so it answers by writing another query.
- [ ] API: list, rename and delete threads. Today it can only return one thread by its id.
- [ ] Run the ten scripted follow-up conversations in `evals/datasets/conversations`. They exist but have not been run, so follow-up accuracy is unknown.

### Database overview and diagram

Asked for on 28 Dec 2026: see what is in a database at a glance, and ask about it.

Today: the Schema tab lists tables and links as text. A question about the structure, such as "give me an overview of the film table", goes down the same path as a data question and is not handled as one about the schema.

- [ ] An "Overview" of each connection: how many tables and rows, the largest tables, how they group together, and which hold personal data. It comes from the stored schema, so opening it needs no model call and no query on the database.
- [ ] A diagram of tables and their links (ER diagram): drag, zoom, search, and fit to screen. Links the database declares and links we inferred look different.
- [ ] Hover a table to light up what it connects to; click it for its columns, keys, description and links. From there: "Ask about this table" and "Open in SQL editor".
- [ ] Large databases open on groups or on one table and its neighbours, not on hundreds of boxes at once.
- [ ] In the chat: "give me an overview of the database", "what is in the film table?", "how are customer and payment connected?" get a written answer with a small diagram. Follow-ups work in the same thread, and can move on to the data.
- [ ] Those answers use table and column names, descriptions and row estimates only. No rows are read, and columns with personal data are named but never sampled.
- [ ] People see only tables they may read, in the diagram and in answers. A link to a hidden table isn't shown.
- [ ] Export the diagram as an image. The same information is available as a list, for screen readers.

### Dashboards built from a request

Someone types "Build a dashboard for the CEO with an overview of sales". The app asks a few questions, then builds an interactive dashboard from their database that they can edit, in the spirit of Power BI.

Today: none of this exists. `docs/PRD.md` lists generated dashboards as out of scope for phase one and as a later idea (sections 3 and 11), so the PRD has to change before work starts.

Agreed with the owner on 28 Dec 2026, by interview. Where the lists below say otherwise, this wins:

- Built before the launch, not after.
- Questions come one at a time, as a chat, and stop early when the request is clear. Never more than 5. (Said aloud on a call: a single form, with fields proposed from the schema. To confirm before building.)
- A tick list of the planned charts is shown before anything is built.
- By hand: drag, resize, rename, remove, change chart type. By typing: new charts and changes to the data ("make this monthly"). No Power BI-style field picker.
- Private at first, with a Share button for the workspace. Everyone may create one; only its maker and admins edit it; others can copy it. Each person sees only tables they may read.
- Data is read on opening and on Refresh, never on a timer.
- Written highlights ("Up 12% on last month") are worked out by the app. Rows never go to the model.
- Clicking a value filters every chart that can be narrowed to it, and offers the rows behind it.
- Dashboards have their own section in the sidebar. Each uses one database.
- In the first version: a date range filter, "Add to dashboard" on answers, export to PDF or image, a full-screen view.
- Clean charts with small touches: numbers count up, charts draw in, cards settle. The mascot helps while asking and building and isn't on the finished page.
- An unclear word such as "revenue" uses one of the 5 questions. An admin can save the answer to the glossary; the glossary is admin-only today.

**1. Ask only what is missing**

- [ ] Read the request against the schema, glossary and table descriptions first. Never ask what they already answer.
- [ ] At most 5 questions, fewer when the request is clear, none when it is complete. All on one screen.
- [ ] Each question has options to click, taken from the schema, a suggested answer already chosen, and room to type another. "Use the suggestions" skips the rest.
- [ ] Ask about what changes the result most: which figures matter, the period, what counts as revenue, how to split it (store, category, region), who will read it.

For a CEO sales overview on Pagila: "Which period?" (this year, last 12 months, all), "Count revenue by payment date or rental date?", "Compare by store, film category or country?"

**2. Show the plan, then build**

- [ ] Show the planned charts as a short list the person can untick or add to before any query runs.
- [ ] Build 5 to 8 charts at first. Each appears as soon as its query finishes; one that fails shows its error and a "Try again" button without stopping the others.
- [ ] A chart the database can't support is left out, with the reason.

**3. Pick the chart that fits**

| What it shows | Chart |
| --- | --- |
| One figure, such as total revenue | Number card, with the change from the period before |
| Change over time | Line or area |
| Comparing categories | Bar |
| Parts of a whole, up to about 6 parts | Pie or donut; bar when there are more |
| Two categories against each other, such as weekday by hour | Heat map |
| Two figures against each other | Scatter |
| Exact values | Table |

**4. Interactive charts**

- [ ] Hover shows the exact value, its label and its share or change, and dims the rest.
- [ ] Click a bar, slice or cell to see the rows behind it. That is a new query through the guard.
- [ ] Filters for the whole dashboard, such as dates and store. Clicking a value in one chart can filter the others.
- [ ] Every chart has "Show SQL", "Open in SQL editor", "Show as table" and "Refresh", and says when its data was read.
- [ ] Hover values also work by keyboard and touch, and colour is never the only way to tell series apart.

**5. Editing**

- [ ] Drag to move, resize, rename, remove and duplicate charts. Change chart type, colours and sorting without a new query.
- [ ] Edit in plain English: "make this monthly", "add top 10 customers".
- [ ] Add any answer from Ask, or any SQL editor result, to a dashboard.
- [ ] Undo, and autosave.
- [ ] Save, list, rename, duplicate and delete dashboards. Sharing inside the workspace comes after that.
- [ ] A formula language like Power BI's DAX is not in the first version. Custom figures are defined in plain English or SQL, and shared definitions such as "revenue" live in the glossary.

**Correct and safe**

- [ ] Every chart query goes through the guard with the read credential, the viewer's table permissions, the row cap and the time limit. A shared dashboard runs with each viewer's own permissions, so nobody sees a table they couldn't query.
- [ ] The model plans charts from the schema and column types. It never sees the rows, so it can't write a summary of the numbers. The browser draws the charts.
- [ ] Totals are computed in SQL, not in the browser from rows that may have been cut at the row cap. A chart whose result was cut says so.
- [ ] All charts use the same definition of a figure and the same period, so two charts never disagree about revenue. The existing double-counting check on joins applies to each query.
- [ ] We store the layout, questions, SQL and chart settings, not the rows. Opening a dashboard runs its queries again, a few at a time, with a short in-browser cache.
- [ ] Building one costs several model calls. Show it against the daily limits. Reopening or refreshing uses no model calls.

**API work**

- [ ] A planning step that returns either questions (5 at most, enforced in code) or a typed dashboard plan, checked before anything runs.
- [ ] Tables and endpoints for dashboards and their charts, and one to run a saved chart with filters. Filter values are passed as query parameters, never pasted into the SQL.
- [ ] An eval set of dashboard requests with the expected figures, so quality is measured before release.
- [ ] A chart library, and a grid library for drag and resize. Both have to work under the content security policy.

First version: questions, plan, build, hover, change type, move, resize, remove, save. Second: click-through to rows, filters across charts, edits in plain English, sharing.

## Changes page by page

| Page | Changes |
| --- | --- |
| Sign in | Two halves: sign-in on the left, a sample question turning into SQL and rows on the right. It should match the index page. |
| Connections | Cards instead of a list: database icon, name, dialect, status. Clear warning when the read credential can write. |
| Connect a database | Short steps with progress, checks as you type, and the privilege result as a checklist. |
| Ask | See below. |
| Schema | Searchable table list on the left, the selected table on the right. Badges for keys, types and personal data. Later: a diagram of how tables link. |
| Glossary | Search, edit in place, and highlighted SQL in verified queries. |
| Approvals | Status badges, a visible countdown, highlighted SQL, and the affected row count as the largest thing on the card. |
| Members | Avatars, role badges, a menu per row, and a confirmation before removing someone. |
| Usage | Progress bars against the daily limits and a 30-day chart with values on hover. |
| Audit | Badges per action, more filters, and rows that open to show details. |
| Trace | A timeline of the stages, so the slow one stands out. |

### Ask page

This is the product, so it comes before the other pages.

- [ ] Opening screen with a large question box and suggested questions. The box stays at the bottom once a conversation starts.
- [ ] Multi-line box: Enter sends, Shift+Enter adds a line.
- [ ] Live steps: finding tables, writing SQL, running the query. Each gets a tick when done.
- [ ] Highlighted SQL with copy.
- [ ] Results table with row hover, right-aligned numbers, column resize, copy cell and CSV download. Sorting covers only the rows already loaded, and says so when the result was cut at the row limit.
- [ ] A chart option when the result suits one, such as films per category.
- [ ] Threads, as described under Conversations.

## Must stay true

- Colour contrast and keyboard use pass the existing accessibility tests (`e2e/a11y.spec.ts`), in both themes.
- Approving and running a write stay two separate, deliberate clicks. No shortcut or animation may hide what will change.
- Result rows stay in the browser. Charts and downloads are made there; rows are never sent to the model.
- Personal-data labels and safety warnings stay visible without hovering.
- The results table keeps drawing only the rows in view, so 1,000 rows stay quick.
- The content security policy (`infra/deploy/web.nginx.conf`) allows only our own scripts and fonts. Fonts ship with the app, and the script that sets the theme can't be inline.
- New packages are kept few, each with a reason in the commit.

## Order of work

1. Colours, fonts, themes, and shared parts: button, card, badge, tooltip, menu, dialog, placeholder, notification.
2. Sidebar and top bar.
3. Ask page with conversations, including the thread endpoints.
4. SQL editor, including its endpoint.
5. Dashboards, first version. This is the largest item and needs the SQL endpoint from step 4.
6. Index page, sign in and Connections, with the first-run checklist.
7. Schema and Approvals.
8. Glossary, Members, Usage, Audit and Trace.
9. Dashboards, second version.
10. The workspace's own model key, if wanted.
11. Command menu, then a pass over hover, keyboard, phone sizes and reduced motion.

Each step is done when `make lint typecheck test` and the browser tests pass, and it has been checked by hand in both themes.

## To decide

- Address of the index page. Suggestion: `/` shows it to visitors, and signed-in users go on to their connections.
- Accent colour. Suggestion: something other than Supabase's green, so dbsay has its own look.
- Dark by default, or follow the system setting. Suggestion: dark, as in Supabase.
- Whether a workspace can add its own model key, or everyone uses our service.
- Whether dashboards come before the deployment tasks or after launch. They change the PRD's scope.
- Whether the public demo gets the SQL editor. Suggestion: yes, on the sample database, with the same daily limits.
- Whether this goes before or after the phase 4 deployment tasks. It needs its own tasks in `TRACKER.md` before work starts, and the new endpoints need to go into `docs/LLD.md`.
