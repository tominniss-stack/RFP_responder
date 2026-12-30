# RFP Response Assistant

[![CI](https://github.com/tominniss-stack/RFP_responder/actions/workflows/ci.yml/badge.svg)](https://github.com/tominniss-stack/RFP_responder/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-0B6670.svg)](LICENSE)
[![WCAG 2.2 AA](https://img.shields.io/badge/a11y-WCAG%202.2%20AA%20%C2%B7%200%20axe%20violations-0B6670.svg)](docs/TESTING.md#accessibility-audit)

When a client sends a request for proposal (an RFP), someone has to read it, work out what each part is asking for, find the right prices and past work, and write a reply. This app does the first draft of that for an agency.

You upload the client's brief as a PDF or Word file. The app splits it into sections, writes a draft answer for each one using your price list and past proposals, and lists every question it couldn't answer, so a person can fill the gaps. When the bid is ready, you export it as a Word file, a PDF or a Google Doc.

The app never guesses. If it doesn't have a price or a piece of evidence, it says so in the draft instead of making one up. It also shows which AI wrote each draft.

The agency in the sample data, Another Marketing Agency, is made up, and so are its clients.

<p align="center">
  <img src="docs/screenshots/rfp-detail-light.png" alt="A bid in the light theme: each section of the brief with its draft answer and the questions still to answer" width="49%">
  <img src="docs/screenshots/tracker-dark.png" alt="The list of bids in the dark theme, with totals at the top" width="49%">
</p>

---

## What it does

- **Reads the brief.** Upload a PDF or Word file, or type a bid in by hand. The app splits it into sections using the document's headings.
- **Sorts each section.** Each one is marked as pricing, standard company wording, strategy, compliance, or missing information. You can change any of these.
- **Writes first drafts.** For each section, the AI uses, in this order: notes from the account manager, the exact prices for the services involved, your past proposals and standard wording. Proposals you won count for more than ones you lost. Each draft records what it was based on.
- **Flags what's missing.** Where it lacks a fact, the draft says `[MORE INFO REQUIRED: …]` and adds an open question. Answer the question, and the app can rewrite that section.
- **Prices each bid.** Start from your standard price list, then adjust rates or add discounts for this client.
- **Gets bids reviewed.** Colleagues can comment, and you can require someone else to approve a bid before it can be exported.
- **Exports.** Download a branded Word file or PDF, or send it to Google Docs with each open question attached as a comment. Google Docs export runs in a practice mode until you connect a Google account.
- **Learns from results.** Mark each bid as won or lost. Future drafts lean on what won.
- **Uses your branding.** Your logos, colours, fonts and document layout.
- **Connects to your CRM.** It can pull deal details from HubSpot, Salesforce, Pipedrive or Zoho. Until you add a key, it only shows what it would do.
- **Keeps confidential bids private.** A bid can be locked so it only uses an AI running on your own computer or server.

## Which AI it uses

You choose in Settings: Claude, Gemini, Groq, or a model running on your own computer or server (anything that works like OpenAI's API, such as Ollama or LM Studio). You can use a cheaper model for sorting sections and a stronger one for writing.

With no AI keys at all, the app uses a built-in practice engine. It writes simple placeholder drafts, and labels them clearly, so you can try everything for free.

## Who can do what

People sign in with an email and password, or through your company's sign-in (Clerk, Auth0 or Okta). Each person has one of four roles:

| Role | Can |
|---|---|
| Viewer | Read bids, comment and approve them |
| Editor | Write and price bids, and add to the knowledge base |
| Brand lead | Everything an editor can, plus branding, tone of voice, services and the standard price list |
| Admin | Everything, including people, AI keys and sign-in settings |

On your own computer, sign-in is off by default, so you can try the app straight away. When you put it online, sign-in is required: the app won't start without it.

## Try it on your computer

You need Python 3.11 or newer and Node 22.12 or newer (24 is best).

```bash
git clone https://github.com/tominniss-stack/RFP_responder.git
cd RFP_responder
./start.sh
```

Then open <http://localhost:3010>. The first run installs everything and adds the sample data: a list of services, a price list and some past proposals, so you can see the drafts using them straight away.

Other ways to start it:

```bash
./start.sh --setup-only                              # install and add sample data, but don't start
./start.sh --ci                                      # start, check both parts respond, then stop
./start.sh --port-backend 8000 --port-frontend 5173  # use different ports
MOCK_LLM=1 ./start.sh                                # always use the practice engine, even with AI keys
```

### Or try it in Docker

```bash
docker compose up --build
```

This runs a demo at <http://localhost:3010> using the practice engine.

## Putting it online for your team

[`docs/DEPLOYMENT.md`](docs/DEPLOYMENT.md) explains each way to host it: one Docker container on your own server, Render, Railway, Fly.io, a Linux server without Docker, or Kubernetes. It also covers creating the first admin, backups and checking your setup.

Start by running `python3 scripts/setup-env.py`. It creates your settings file with a new encryption key, so AI keys are stored encrypted.

Run only one copy of the app per database. The database is a single file, and two copies writing to it at once would damage it.

## Settings

Most settings live on the app's **Settings** page, so you don't need to edit files to get started. This includes the AI models, keys, the company prompt and tone of voice, branding, services and prices. Once saved, AI keys are never shown in full again, only their last four characters.

The settings file (`.env`) is for things the app needs before it starts, such as how people sign in and where the database lives. [`.env.example`](.env.example) lists them all, with notes.

### Connecting Google Docs

Until you set this up, Google Docs export runs in practice mode, and the app shows a banner saying **NEEDS REAL GOOGLE CREDENTIALS TO TEST LIVE EXPORT**. To connect it:

1. In Google Cloud, create a project, turn on the **Google Docs API** and **Google Drive API**, create a **service account** and download its key file.
2. Save the key file as `credentials.json` in the project folder. Git ignores it, so it won't be committed. [`credentials.json.placeholder`](credentials.json.placeholder) shows its shape.
3. Install Google's libraries: `pip install google-api-python-client google-auth`.
4. In **Settings**, turn off the practice export mode and check the path to the key file.

If the key file or the libraries are missing, export stops with an error rather than quietly falling back to practice mode.

## Accessibility

The app aims to meet WCAG 2.2 at level AA:
- It works with a keyboard alone, and focus is always visible.
- Pages are marked up for screen readers, and messages are announced as they appear.
- It respects a reduced-motion setting, and buttons are large enough to tap.

An automated check of every page and dialog, in both light and dark themes, finds no problems. Colours come from a small set of named colours, and a test checks that every pairing has enough contrast. See [`docs/TESTING.md`](docs/TESTING.md#accessibility-audit).

<p align="center">
  <img src="docs/screenshots/kb-light.png" alt="The knowledge base of past proposals, case studies and standard wording, in the light theme" width="49%">
  <img src="docs/screenshots/settings-dark.png" alt="The settings page in the dark theme, where you choose the AI for each job" width="49%">
</p>

## Running the tests

```bash
npm test                # all backend and integration tests
npm run test:backend    # backend tests only
npm run test:e2e        # integration tests only
npm run test:tiers      # end-to-end checks of whole features
npm run lint:theme      # checks that only the app's named colours are used
npm run audit:a11y      # accessibility check of every page (start the app first)
```

GitHub runs the backend, integration and end-to-end tests on every change to `main` and every pull request.

## More detail

- [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md): how the app is built
- [`docs/TESTING.md`](docs/TESTING.md): how it's tested
- [`docs/DEPLOYMENT.md`](docs/DEPLOYMENT.md): how to host it
- [`ROADMAP.md`](ROADMAP.md): what's been done and what's next

## Licence

[MIT](LICENSE). Every client, person, company number and address in the sample data is made up.
