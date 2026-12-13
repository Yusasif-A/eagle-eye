# 🦅 Eagle Eye

**INEC's results, checked by the people who were there.**

After counting, the presiding officer pastes the result sheet (Form EC8A) at the polling unit, and INEC uploads a copy to IReV. Many Nigerians say their votes didn't count, but nobody can easily check whether the two copies agree. Eagle Eye does it in two parts:

1. **IReV results, read by AI.** Every IReV result sheet is read by AI (PaddleOCR + Gemma): each party's votes, the totals and the unit's codes. The dashboard shows them by LGA → ward → polling unit, filterable by party. INEC's own sheets are checked too: sums that don't add up, more votes than accredited voters, figures that disagree with words, overwritten numbers. The IReV image is shown exactly as INEC published it.
2. **Community cross-check.** Voters photograph the sheet at their polling unit and send it on **WhatsApp** or upload it on the site. Each photo is checked for editing and AI generation, compared with IReV party by party, and every difference is public. Anyone can dispute a photo with a better one and comment.

Works for any election on IReV. Nothing is tied to one state.

## Run it

```bash
pip install -r requirements.txt
cp .env.example .env                 # add your Gemma (and PaddleOCR) endpoints

python fetch_irev.py https://irev.inecnigeria.org/elections/<id> --per-lga 5   # sample sheets from every LGA
python import_irev.py data/irev      # AI reads each sheet once (cached in data/irev/readings.json)
python app.py                        # http://localhost:5010
```

With no `MONGO_URI` the app runs on an in-memory database and reloads the IReV results from `data/irev` on every start. Set `MONGO_URI` to keep community uploads. `DEMO_UPLOADS=true` adds clearly labelled demo community photos for a walkthrough.

**Which reader?** `compare_readers.py data/irev` runs both on the same real sheets. On 12 Osun sheets, PaddleOCR + Gemma read 12/12 and had the party votes add up on 11/12; Gemma alone read 11/12 and 8/12. So PaddleOCR + Gemma is used whenever `OCR_ENDPOINT` is set.

## Files

| | |
|---|---|
| `app.py` | WhatsApp webhook and conversation |
| `fetch_irev.py` / `import_irev.py` | sample sheets from IReV / read and load them |
| `pipeline.py` | every photo: file forensics → lossless metadata removal → AI read → sums → trust score |
| `vision.py` / `ocr.py` / `forensics.py` | sheet reader / PaddleOCR pass / edited and AI-image checks |
| `results.py` | IReV records, community uploads, comparison, LGA/ward/PU roll-ups, comments |
| `units.py` | the election and the polling-unit register (`29-30-01-016` = state-LGA-ward-PU) |
| `dashboard.py` + `dashboard/` | public site and API, moderator console |
