# Demo checklist

Four precautions for the live demo (Streamlit → ZIP → local HTTP server). None of them changes code.

1. **Time budget: 1800 s.** `source setup_demo.sh` (macOS/Linux) or `. .\setup_demo.ps1` (Windows) now sets
   `PROJECT_TIMEOUT_SECONDS=1800`. Without it the Streamlit UI stops a run after 900 s, which is not enough for
   feature-based apps, and the run ends as `stopped`. Check before starting: `echo $PROJECT_TIMEOUT_SECONDS`.
2. **Backup ZIP and screen recording.** A `stopped` or `failed` run shows only the result JSON; the interface offers
   no ZIP download. Keep the ZIP of the successful rehearsal run and the screen recording ready before the
   presentation, and switch to them if the live run fails.
3. **Same prompt, different result.** The LLM client sends no temperature, so the model uses its own default and
   output changes from run to run. A prompt that worked in rehearsal can still fail live, which is why step 2 is
   required. Use the rehearsal prompt and commit.
4. **Fresh API key.** Use an AI Studio key that has not been used that day. A feature-based app makes many LLM
   calls, and the free tier answers with 429 once its daily quota runs out.

Opening the ZIP: unzip it, then in that folder run `python3 -m http.server 8000` and open http://localhost:8000.
