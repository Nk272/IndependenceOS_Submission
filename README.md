# Independence OS

[Watch the 30-second demo](docs/IndependenceOS-Demo.mp4)

After a child’s emergency visit for asthma, **Guardian** flags the follow-up, **Scribe** drafts a source-linked SOAP note, and **RCM** submits a simulated claim after clinician approval. All patient data is synthetic.

## Submission files

- [Research note](docs/Nikunj_Goyal_Independence_OS_Research_Note.pdf) — clinical and billing rules, primary sources and assumptions
- [Design document](docs/Nikunj_Goyal_Independence_OS_Design_Document.pdf) — architecture, schema, data contracts and failure handling
- [Evaluation plan](docs/Nikunj_Goyal_Independence_OS_Evaluation_Plan.pdf) — 30 visits, 36 workflow checks and preregistered thresholds
- [Evaluation report](docs/Nikunj_Goyal_Independence_OS_Evaluation_Report.pdf) — results and failures across rules-based, LLM and hybrid approaches

## Run locally

With Git, Make and uv installed, run `make demo` from a full clone and open [the clinic](http://127.0.0.1:8765). No API key is required.

Use `make eval` for the baseline or `make replay-all` to verify [saved results](reports/) offline. See the [run guide](docs/Running.txt) for setup and tool disclosures.
