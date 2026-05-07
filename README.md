# Quora Discussion Scraper (ID) for NLP Research

Scrape structured answer data from Indonesian Quora threads for NLP research and analysis. The scraper renders JavaScript, scrolls to load answers, expands truncated content, and exports data in CSV, JSON, and XLSX formats.

## Features

- JavaScript rendering via Playwright
- Auto-scroll with no-change stop
- Expands "More" and comment sections
- Dedupe by answer ID/URL/content
- Exports CSV, JSON, and XLSX

## Requirements

- Python 3.10+
- Playwright browsers

Install dependencies:

```bash
pip install -r requirements.txt
playwright install
```

## Usage

### Basic run (uses default URL)

```bash
python scraper.py
```

### Custom URL

```bash
python scraper.py "https://id.quora.com/your-thread"
```

### Login (manual, recommended)

Quora often hides answers unless you are signed in. Use a persistent profile so you only log in once.

```bash
python scraper.py --login --user-data-dir profile --browser-channel chrome
```

Steps:

1. A browser window opens.
2. Log in normally.
3. Return to the terminal and press Enter.

If profile/ already exists, the scraper will reuse it automatically. Next runs can be as short as:

```bash
python scraper.py
```

### Fast preset

```bash
python scraper.py --user-data-dir profile --fast
```

### Strict URL (stop on redirect)

```bash
python scraper.py --user-data-dir profile --strict-url
```

### Pin URL (best-effort)

Prevent the Quora SPA from navigating to other questions while scrolling.

```bash
python scraper.py --user-data-dir profile --pin-url
```

### Progress logging

```bash
python scraper.py --user-data-dir profile --log-progress-every 5
```

Disable progress logs:

```bash
python scraper.py --user-data-dir profile --log-progress-every 0
```

## Output

Files are written to output/ with the prefix from `--output-prefix` (default: `quora_data`).

- output/quora_data.csv
- output/quora_data.json
- output/quora_data.xlsx

Add `--append-timestamp` to avoid overwriting.

## Extracted Fields

- question_title
- answer_id
- username
- profile_url
- answer_content
- answer_time
- upvotes
- comments_count
- share_count
- answer_url
- scraped_at

## Folder Structure

```text
.
├── scraper.py
├── requirements.txt
├── README.md
├── .gitignore
├── output/
│   └── .gitkeep
└── logs/
    └── .gitkeep
```

## Notes

- CAPTCHA can appear; solve it manually in the opened browser.
- output/, logs/, and profile/ are ignored by git to avoid leaking data or sessions.
- Scrape responsibly and only public content.
- If Quora redirects your target URL, use `--strict-url` to stop the run and avoid mixing questions.
- Scrolling is anchored to the last visible answer to reduce SPA redirects during infinite scroll.
