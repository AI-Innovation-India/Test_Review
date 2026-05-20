# Quick Start Guide

Get the Tracking AI Test Review System running in 5 minutes.

## Step 1: Setup Environment (2 min)

```bash
cd d:\Test Review\tracking_ai_test_review

# Create Python virtual environment
python -m venv venv
venv\Scripts\activate  # PowerShell

# Install dependencies
pip install -r requirements.txt
```

## Step 2: Configure Azure OpenAI (2 min)

```bash
# Copy environment template
cp .env.example .env

# Edit .env with your Azure OpenAI credentials
# (You'll need: API Key, Endpoint, Deployment Name)
```

Get these from Azure Portal:
1. Go to your Azure OpenAI resource
2. Copy API Key from "Keys and Endpoint"
3. Note the deployment name (usually "gpt-4")

## Step 3: Configure Pipeline (1 min)

```bash
# Copy config template
cp config.yaml.example config.yaml

# Edit config.yaml with your values
# - v2_app_url: your Tracking Next staging URL
# - risk_areas: areas your team cares about
```

## Step 4: Run with Sample Data (immediate)

```bash
# Try with included sample data
python run.py \
  --v1-tests examples/v1_tests_sample.json \
  --v2-tests examples/v2_tests_sample.json \
  --config config.yaml \
  --output-dir results
```

**Output:** Check `results/report_*.md` for the test validation report!

## Step 5: Run with Your Real Data

```bash
# Export V1 tests from Azure DevOps → v1_tests.json
# Collect V2 tests from team → v2_tests.json

python run.py \
  --v1-tests ./v1_tests.json \
  --v2-tests ./v2_tests.json \
  --config config.yaml \
  --output-dir results
```

---

## Troubleshooting

**"ModuleNotFoundError: No module named 'langchain'"**
```bash
pip install -r requirements.txt
```

**"AZURE_OPENAI_API_KEY not set"**
```bash
# Check .env file
cat .env

# Or set directly
$env:AZURE_OPENAI_API_KEY = "your-key"
```

**"Connection refused"**
- Verify your Azure OpenAI endpoint is correct
- Check firewall/VPN if needed

---

## Next Steps

1. **Test with your real data** - Replace sample JSON with actual V1/V2 tests
2. **Review the report** - Share results with your QA team
3. **Enhance with Copilot** - Use GitHub Copilot Chat to improve the system
4. **Schedule runs** - Set up daily/weekly execution via scheduled tasks

---

## File Structure

```
tracking_ai_test_review/
├── main.py              # Core 4-layer pipeline
├── run.py               # CLI entry point (what you run)
├── utils/
│   ├── config.py        # Azure OpenAI configuration
│   └── prompts.py       # System prompts for each layer
├── examples/
│   ├── v1_tests_sample.json
│   └── v2_tests_sample.json
├── results/             # Generated reports go here
├── .env                 # Your Azure credentials
├── config.yaml          # Pipeline context
├── requirements.txt
└── README.md
```

---

## Getting Help

- **Check logs:** Look in `results/state_*.json` for detailed execution info
- **Read README:** Full documentation in `README.md`
- **Use Copilot:** Ask GitHub Copilot Chat for help improving the system
- **Blueprint:** See `ai_test_review_context_engineering.md` for design details

---

Good luck! 🚀
