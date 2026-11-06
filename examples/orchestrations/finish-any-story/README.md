# Finish Any Story

Upload the opening of a story as a text file; a Claude agent writes the ending.

```
Story Start (start)  ──▶  Storyteller (agent, Claude)  ──▶  The End (end)
```

All three are on the mainflow, so each runs in **pass-through** mode: it takes the work and hands it
on. The Storyteller has no out port; the mainflow continues from it to The End.

This example is about the two things that flow between components:

- The **artifact** is the work itself: here, the story. It comes in as a file, travels on as text and comes back as a file. A component passes it on, or replaces it.
- **Response data** is small, named facts about the work: word counts, the model, token counts.

When an agent replaces the artifact, the platform keeps a **snapshot** of each version, so you can
compare the story before and after Claude touched it.

You need an Anthropic API key.

## What is in this folder

| Path | What it is |
| --- | --- |
| `finish-any-story.cborchestration.json` | The import file for the platform. |
| `run.ipynb` | Runs the orchestration locally with the SDK. |
| `orchestration.yaml`, `perceivo.yaml`, `lighthouse.txt` | The graph, the local configuration and a sample story file, used by the local run. |
| `run_on_platform.py` | Starts a run on the platform, polls it and downloads the file it returns. |
| `story-start/`, `storyteller/`, `the-end/` | One folder per component: its code, its YAML, its import file and a README. |

## Run it on the platform

1. **Import.** Open **Orchestrations**, choose **Import**, and pick
   `finish-any-story.cborchestration.json`. The import reports that the orchestration failed
   validation, because no key is bound to the Storyteller yet. Choose **Import as draft**.
2. **Attach the secret.** Select the **Storyteller** node. In the Inspector, under **Secrets**, pick
   your organization's Anthropic key from the list (or **+ New secret** to add one). The
   `ANTHROPIC_API_KEY` row shows **Bound**. The Storyteller is the only component that reads it.
3. **Parameters.** None. No component in this example takes parameters.
4. **Publish and run.** **File → Publish**, then open **Runner**, choose **Start Run** and upload a
   `.txt` file with the first lines of a story, for example `lighthouse.txt`.

In the run, compare the **artifact** (the whole story) with the **response data** (the counts),
open the **snapshots** to see the story before and after the Storyteller, and read the **logs**.

## Start, poll, download

A run is asynchronous, however you start it: you start it, you wait for it to finish, and you collect
what it returned. Here that is a file, `finished-story.txt`.

**In the platform:** in **Observe**, open **Logs**, then **Snapshots**, and choose **Download** on the
artifact The End returned.

**From code:** `run_on_platform.py` does all three steps with `perceivo-client`.

```bash
pip install perceivo-client
export PERCEIVO_API_KEY=<your service account key>
python run_on_platform.py <orchestration id> lighthouse.txt
```

It starts the run with `client.orchestrations.run`, polls `client.runs.get` until the run finishes,
then saves the file from `client.runs.artifacts`.

## Run it locally with the SDK

1. Install the SDK:

   ```bash
   pip install perceivo==1.0.1
   ```

2. Set your key. Either put `ANTHROPIC_API_KEY=<your key>` in a `.env` file in this folder, or set
   `ANTHROPIC_API_KEY` as an environment variable. `perceivo.yaml` reads `.env` first, then the
   environment. `.env` is git-ignored; never commit it.
3. Open `run.ipynb` from this folder and run the cells top to bottom. It sends `lighthouse.txt`
   as a file artifact, saves the file the run returns and prints the response data separately.

   To run it from the terminal instead:

   ```bash
   perceivo run orchestration . --input-artifact-file lighthouse.txt --input-mime text/plain
   ```

`perceivo.yaml` sets `llm: local`, which lets the agent call Anthropic for real. Change it to
`llm: mock` to run offline with a canned reply.

## The components

- [`story-start/`](story-start/README.md) reads the story file, makes its text the artifact and puts
  its word count into the response data.
- [`storyteller/`](storyteller/README.md) reads the story from the artifact, asks Claude for an
  ending, and returns a **new** artifact holding the whole story. That change is what the platform
  snapshots.
- [`the-end/`](the-end/README.md) returns the finished story as a file, `finished-story.txt`, and
  reports `total_words`, `words_added` and `model`.
