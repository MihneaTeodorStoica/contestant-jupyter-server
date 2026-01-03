# Submission Proxy Server

A proxy server that sits between the JupyterLab extension and the backend judge API. It downloads and executes a custom pre-submission script from S3 before forwarding submissions to the judge.

## Features

- **S3 Script Execution**: Downloads and runs a Python script from S3 before each submission
- **CORS Support**: Handles cross-origin requests from the JupyterLab frontend
- **Request Proxying**: Forwards requests to the backend judge API
- **Environment Validation**: Pre-submission script can validate files before submission

## Environment Variables

| Variable | Description | Required |
|----------|-------------|----------|
| `PROXY_PORT` | Port to run proxy server on | No (default: 9000) |
| `JUDGE_BASE_URL` | Backend judge API base URL | Yes |
| `S3_URL` | S3 endpoint URL | Yes (for script execution) |
| `S3_BUCKET` | S3 bucket containing pre-submission script | Yes (for script execution) |
| `S3_ACCESS_KEY_ID` | S3 access key ID | Yes (for script execution) |
| `S3_ACCESS_KEY_FILE` | Path to file containing S3 secret key (Docker secret) | Yes (for script execution) |
| `S3_SCRIPT_KEY` | S3 object key for the script | No (default: presubmit.py) |

## Endpoints

### GET /health
Health check endpoint

**Response:**
```json
{
  "status": "healthy"
}
```

### GET /tasks
Proxy for fetching available tasks

**Query Parameters:**
- `org`: Organization slug
- `comp`: Competition slug

**Headers:**
- `Authorization`: Bearer token

### POST /submit
Proxy for submitting code with pre-submission script execution

**Query Parameters:**
- `org`: Organization slug
- `comp`: Competition slug
- `task`: Task ID

**Form Data:**
- `sourceCode`: Source code file
- `output`: Output file
- `note`: Optional submission note

**Headers:**
- `Authorization`: Bearer token

## Pre-submission Script

The script downloaded from S3 receives the following environment variables:

| Variable | Description |
|----------|-------------|
| `TASK_ID` | The task being submitted to |
| `ORG_SLUG` | Organization slug |
| `COMP_SLUG` | Competition slug |
| `SOURCE_FILE` | Path to source code file |
| `OUTPUT_FILE` | Path to output file |

**Example script (presubmit.py):**
```python
import os
import sys

# Get file paths from environment
source_file = os.environ['SOURCE_FILE']
output_file = os.environ['OUTPUT_FILE']
task_id = os.environ['TASK_ID']

# Validate files exist
if not os.path.exists(source_file):
    print(f"Error: Source file not found", file=sys.stderr)
    sys.exit(1)

if not os.path.exists(output_file):
    print(f"Error: Output file not found", file=sys.stderr)
    sys.exit(1)

# Custom validation logic
with open(output_file, 'r') as f:
    content = f.read()
    if len(content) == 0:
        print("Error: Output file is empty", file=sys.stderr)
        sys.exit(1)

print(f"Validation passed for task {task_id}")
sys.exit(0)
```

The script must exit with code 0 for success. Any non-zero exit code will reject the submission.

## Docker

### Build
```bash
docker build -t submission-proxy .
```

### Run
```bash
docker run -p 9000:9000 \
  -e JUDGE_BASE_URL=http://backend:8080 \
  -e S3_URL=https://s3.amazonaws.com \
  -e S3_BUCKET=my-bucket \
  -e S3_ACCESS_KEY_ID=AKIAIOSFODNN7EXAMPLE \
  -v /run/secrets/s3_secret_key:/run/secrets/s3_secret_key \
  -e S3_ACCESS_KEY_FILE=/run/secrets/s3_secret_key \
  submission-proxy
```

## Development

### Local Development
```bash
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt

export JUDGE_BASE_URL=http://localhost:8080
export PROXY_PORT=9000
# Optional S3 configuration
export S3_URL=https://s3.amazonaws.com
export S3_BUCKET=my-bucket
export S3_ACCESS_KEY_ID=xxx
export S3_SECRET_ACCESS_KEY=yyy

python proxy_server.py
```

### Testing

Test health endpoint:
```bash
curl http://localhost:9000/health
```

Test tasks proxy:
```bash
curl http://localhost:9000/tasks?org=organization1&comp=competition1 \
  -H "Authorization: Bearer YOUR_TOKEN"
```

Test submission:
```bash
curl -X POST http://localhost:9000/submit?org=organization1&comp=competition1&task=1 \
  -H "Authorization: Bearer YOUR_TOKEN" \
  -F "sourceCode=@source.py" \
  -F "output=@output.csv" \
  -F "note=Test submission"
```
