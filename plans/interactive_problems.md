NOT READY, ARCHITECTURE INVOLVES RE-CALLING CONTESTANT CODE

# Implementation Plan: Interactive Bot Matches in nsjail

## Overview

Enable interactive bot-vs-bot matches where contestant code plays against committee code, both running inside nsjail sandboxes. Contestant bots communicate via stdin/stdout (JSON protocol), while game orchestration logic lives in pre-judging scripts.

## Architecture

### Current Flow
```
Pre-judging script → runs directly via subprocess.run (unsandboxed)
  ↓ reads: contestant_output, test_data
  ↓ writes: submission.csv
  ↓ outputs: stdout → prejudgingScriptOutput
```

### New Flow
```
Pre-judging script (game orchestrator) → runs in outer nsjail
  ↓ For each contestant move:
  ├─→ Executes contestant code via inner nsjail subprocess
  │   ├─ stdin: BoardState JSON
  │   └─ stdout: Move JSON
  ├─→ Validates move
  └─→ Committee bot makes counter-move
  ↓ writes: submission.csv (game result)
  ↓ outputs: stdout with detailed game log
```

### Key Design Decisions

**Approach: One-Shot per Move**
- Each move spawns a fresh nsjail process with contestant code
- Pros: Simple isolation, natural per-move timeouts, clean error recovery
- Cons: Higher overhead (acceptable for turn-based games)
- Alternative (long-running process) can be added later if needed

**Protocol: JSON over stdin/stdout**
- Board state sent as JSON to contestant stdin
- Contestant returns move as JSON via stdout
- Stateless: full game history included in each board state

**Sandboxing: Two-layer nsjail**
- Outer layer: Game orchestrator (pre-judging script) runs in nsjail
- Inner layer: Each contestant move runs in nested nsjail with stricter limits
- Committee bot logic embedded in orchestrator script

## Implementation Steps

### 1. Install nsjail in submission-proxy Container

**File:** [submission-proxy/Dockerfile](../../../Documents/git-repos/nitro/contestant-jupyter-server/submission-proxy/Dockerfile)

**Changes:**
- Add nsjail build dependencies and compilation
- Copy new utility files (nsjail_runner.py, nsjail_contestant.cfg)

**What to add:**
```dockerfile
# After line 3 (WORKDIR /app), add:
# Install nsjail build dependencies and runtime requirements
RUN apt-get update && apt-get install -y \
    libnl-route-3-200 \
    libprotobuf23 \
    git \
    build-essential \
    autoconf \
    bison \
    flex \
    libtool \
    pkg-config \
    libnl-route-3-dev \
    libprotobuf-dev \
    protobuf-compiler \
    && rm -rf /var/lib/apt/lists/*

# Clone and build nsjail
RUN git clone --depth 1 https://github.com/google/nsjail.git /tmp/nsjail && \
    cd /tmp/nsjail && \
    make && \
    mv nsjail /usr/local/bin/ && \
    cd / && \
    rm -rf /tmp/nsjail

# After line 11 (COPY no_op.py .), add:
COPY nsjail_runner.py .
COPY nsjail_contestant.cfg .
```

### 2. Create nsjail Configuration File

**File:** [submission-proxy/nsjail_contestant.cfg](../../../Documents/git-repos/nitro/contestant-jupyter-server/submission-proxy/nsjail_contestant.cfg) (new)

**Purpose:** Reusable nsjail config for executing contestant code with strict resource limits

**Key settings:**
- Time limit: 5 seconds per move
- Memory limit: 512MB RAM
- CPU limit: 10 CPU seconds
- Filesystem: Read-only /usr, /lib, /bin; writable tmpfs /tmp
- Network: Disabled via clone_newnet
- Work directory: Bind-mounted at runtime from host temp dir

**Full configuration:** ~50 lines covering execution mode, resource limits, filesystem mounts, cgroups, and security settings

### 3. Create nsjail Runner Utility

**File:** [submission-proxy/nsjail_runner.py](../../../Documents/git-repos/nitro/contestant-jupyter-server/submission-proxy/nsjail_runner.py) (new)

**Purpose:** Reusable Python module that pre-judging scripts can import to execute contestant code in nsjail

**Key features:**
- `NsjailRunner` class with `execute(stdin_data)` method
- Creates temporary work directory for each execution
- Copies contestant code into isolated workspace
- Runs nsjail with proper bind mounts
- Returns structured `ExecutionResult` with success status, stdout, stderr, elapsed time, and timeout flag
- Comprehensive error handling for timeouts, crashes, and invalid output

**Size:** ~150 lines

**Usage in pre-judging scripts:**
```python
from nsjail_runner import NsjailRunner

runner = NsjailRunner('contestant_output', timeout=5.0)
result = runner.execute(stdin_data='{"board": [...]}')
if result.success:
    move = json.loads(result.stdout)
```

### 4. Create Example Game Orchestrator Template

**File:** [submission-proxy/example_game_orchestrator.py](../../../Documents/git-repos/nitro/contestant-jupyter-server/submission-proxy/example_game_orchestrator.py) (new)

**Purpose:** Reference implementation showing how to write pre-judging scripts for interactive games

**Components:**
1. **Protocol definitions** (BoardState, Move dataclasses with JSON serialization)
2. **ContestantExecutor** (wraps NsjailRunner, tracks cumulative time budget)
3. **Game logic** (example: TicTacToe with board state, move validation, win detection)
4. **Committee bot** (simple AI strategy)
5. **Main orchestrator** (game loop alternating between contestant and committee)
6. **Output generation** (submission.csv + detailed JSON game log)

**Game loop pattern:**
```python
while not game_over:
    # Prepare board state for contestant
    board_state = BoardState(board, player, valid_moves, history, time_remaining)

    # Execute contestant move in nsjail
    move = contestant_executor.execute_move(board_state)

    # Validate and apply move
    if not valid:
        result = "FORFEIT"
        break

    # Committee bot counter-move
    committee_move = committee_bot.select_move(board)

    # Check win/draw conditions
```

**Error handling:**
- Syntax errors, runtime exceptions → FORFEIT
- Timeouts, invalid JSON, illegal moves → FORFEIT
- All errors logged to game transcript

**Size:** ~400 lines (comprehensive reference implementation)

### 5. Create Example Contestant Bot

**File:** [submission-proxy/example_contestant_bot.py](../../../Documents/git-repos/nitro/contestant-jupyter-server/submission-proxy/example_contestant_bot.py) (new)

**Purpose:** Template for contestants showing the stdin/stdout protocol

**Structure:**
```python
import json
import sys

def select_move(board_state):
    # Game logic here
    valid_moves = board_state['valid_moves']
    return valid_moves[0]  # Pick first move

def main():
    board_state = json.loads(sys.stdin.read())
    move = select_move(board_state)
    print(json.dumps(move))

if __name__ == "__main__":
    main()
```

**Size:** ~30 lines

### 6. Update Docker Compose Configuration

**File:** [docker-compose.yml](../../../Documents/git-repos/nitro/contestant-jupyter-server/docker-compose.yml)

**Changes:** Add Linux capabilities required for nsjail to create namespaces

**What to add:**
```yaml
# Under submission-proxy service (after line 24), add:
    cap_add:
      - SYS_ADMIN  # Required for mount namespaces
      - NET_ADMIN  # Required for network namespaces
    security_opt:
      - apparmor:unconfined  # Required for some nsjail features
```

**Why:** nsjail needs `SYS_ADMIN` to create mount/PID namespaces and `NET_ADMIN` for network isolation.

### 7. No Changes Needed to proxy_server.py

The existing pre-judging script execution flow (lines 388-410 in [proxy_server.py](../../../Documents/git-repos/nitro/contestant-jupyter-server/submission-proxy/proxy_server.py)) already:
- Runs scripts in temporary directory with `contestant_output` and `test_data` files
- Captures stdout to `prejudgingScriptOutput`
- Reads generated `submission.csv`
- Has 30-second timeout (covers entire game)

Game orchestrators internally use nsjail via `nsjail_runner.py`, which is transparent to the proxy server.

## Protocol Specification

### BoardState JSON (sent to contestant stdin)
```json
{
  "board": [[" ", "X", " "], [" ", "O", " "], [" ", " ", " "]],
  "player": "X",
  "valid_moves": [{"row": 0, "col": 0}, {"row": 0, "col": 2}],
  "move_history": [
    {"row": 0, "col": 1, "player": "X"},
    {"row": 1, "col": 1, "player": "O"}
  ],
  "time_remaining_ms": 25000
}
```

### Move JSON (received from contestant stdout)
```json
{
  "row": 0,
  "col": 2
}
```

### Error Handling
| Error Type | Result | Output |
|------------|--------|--------|
| Syntax error | FORFEIT | stderr in game log |
| Runtime exception | FORFEIT | Exception details |
| Timeout (per move) | FORFEIT | "Move timeout" message |
| Timeout (total budget) | FORFEIT | "Total time exceeded" |
| Invalid JSON | FORFEIT | Parse error |
| Illegal move | FORFEIT | "Illegal move" message |

### Output Format

**submission.csv** (for judge API):
```csv
result,winner,moves_count,time_used_ms,error_message
WIN,X,7,3450,
FORFEIT,O,3,1200,Contestant timeout on move 4
```

**prejudgingScriptOutput** (detailed game log):
```json
{
  "result": "WIN",
  "winner": "X",
  "total_moves": 7,
  "time_used_ms": 3450,
  "final_board": [[...], [...], [...]],
  "move_log": [
    {"player": "contestant", "move": {"row": 0, "col": 1}, "time_used_ms": 450},
    {"player": "committee", "move": {"row": 1, "col": 1}}
  ]
}
```

## Security Guarantees

**Resource Limits (per move):**
- Time: 5 seconds wall time, 10 CPU seconds
- Memory: 512MB RAM via cgroup
- File size: 10MB writes
- Processes: Max 50 PIDs
- File descriptors: Max 64

**Isolation:**
- Network: Completely disabled (clone_newnet)
- Filesystem: Read-only system directories, isolated /tmp (50MB tmpfs)
- Processes: Separate PID namespace
- IPC: Separate IPC namespace
- UTS: Separate hostname namespace

**Total game timeout:** 30 seconds (enforced by proxy_server.py)

## Verification Steps

### Build and Deploy
```bash
cd /home/cluntraru/Documents/git-repos/nitro/contestant-jupyter-server
docker-compose build submission-proxy
docker-compose up -d submission-proxy
```

### Test nsjail Installation
```bash
docker exec submission-proxy nsjail --version
# Should output: nsjail version 3.x
```

### Test Example Orchestrator Locally
```bash
# Create test contestant_output file
cat > /tmp/test_bot.py << 'EOF'
import json, sys
board = json.loads(sys.stdin.read())
print(json.dumps(board['valid_moves'][0]))
EOF

# Copy to test directory
cp /tmp/test_bot.py /tmp/contestant_output

# Run orchestrator
docker exec submission-proxy python3 example_game_orchestrator.py

# Verify outputs:
# - submission.csv exists with game result
# - stdout contains detailed JSON game log
```

### End-to-End Test via Jupyter
1. Upload `example_game_orchestrator.py` to S3 as pre-judging script for test task
2. Submit `example_contestant_bot.py` via Jupyter interface
3. Verify:
   - Submission succeeds
   - `prejudgingScriptOutput` contains game log
   - submission.csv forwarded to judge API
   - No permission errors in logs

### Security Verification
```bash
# Test network isolation (should fail)
cat > /tmp/network_test.py << 'EOF'
import urllib.request
urllib.request.urlopen('http://google.com')
EOF

# Test filesystem access (should fail)
cat > /tmp/fs_test.py << 'EOF'
with open('/etc/passwd') as f: print(f.read())
EOF

# Test memory limit (should be killed)
cat > /tmp/mem_test.py << 'EOF'
data = 'x' * (1024 ** 3)  # 1GB allocation
EOF
```

## Critical Files Summary

### New Files (to create)
1. [submission-proxy/nsjail_contestant.cfg](../../../Documents/git-repos/nitro/contestant-jupyter-server/submission-proxy/nsjail_contestant.cfg) - nsjail config (~50 lines)
2. [submission-proxy/nsjail_runner.py](../../../Documents/git-repos/nitro/contestant-jupyter-server/submission-proxy/nsjail_runner.py) - Reusable executor (~150 lines)
3. [submission-proxy/example_game_orchestrator.py](../../../Documents/git-repos/nitro/contestant-jupyter-server/submission-proxy/example_game_orchestrator.py) - Reference implementation (~400 lines)
4. [submission-proxy/example_contestant_bot.py](../../../Documents/git-repos/nitro/contestant-jupyter-server/submission-proxy/example_contestant_bot.py) - Contestant template (~30 lines)

### Files to Modify
1. [submission-proxy/Dockerfile](../../../Documents/git-repos/nitro/contestant-jupyter-server/submission-proxy/Dockerfile) - Add nsjail installation (~25 lines added)
2. [docker-compose.yml](../../../Documents/git-repos/nitro/contestant-jupyter-server/docker-compose.yml) - Add capabilities (~5 lines added)

### Files to Read (unchanged)
1. [submission-proxy/proxy_server.py](../../../Documents/git-repos/nitro/contestant-jupyter-server/submission-proxy/proxy_server.py) - Existing script execution (lines 388-410)
2. [submission-proxy/no_op.py](../../../Documents/git-repos/nitro/contestant-jupyter-server/submission-proxy/no_op.py) - Fallback script

## Future Enhancements

**Option A (Long-Running Process):** For games requiring <100ms response times, modify orchestrator to keep contestant process alive across moves. Use protocol delimiter between board states. Requires mode: LISTEN in nsjail config.

**Advanced Features:**
- Replay system with move-by-move visualization
- Multiple committee bot difficulty levels
- Parallel game execution for tournaments
- ELO rating system
- Support for games with hidden information (separate views for each player)

**Alternative Games:** Architecture supports chess (python-chess + PGN), Go (SGF format), card games, and any turn-based strategy game.

## Summary

This implementation enables secure, interactive bot matches by:
1. Installing nsjail in the submission-proxy container
2. Creating reusable utilities (nsjail_runner.py) for executing contestant code
3. Providing comprehensive templates for game orchestrators and contestant bots
4. Using two-layer nsjail sandboxing with strict resource limits
5. Maintaining full compatibility with existing submission flow

No changes to proxy_server.py or existing workflows - game orchestration is fully encapsulated in pre-judging scripts that get uploaded to S3.
