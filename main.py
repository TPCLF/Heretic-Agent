import requests, json, os, time, threading, hashlib
from duckduckgo_search import DDGS

LM_URL = os.getenv("HERETIC_LM_URL", "http://127.0.0.1:1234/v1/chat/completions")
MODEL = os.getenv("HERETIC_MODEL", "local-model")
LM_KEY = os.getenv("HERETIC_LM_KEY")

WORKSPACE = "./workspace"
MEMORY_DIR = "./heretic_memory"

os.makedirs(WORKSPACE, exist_ok=True)
os.makedirs(MEMORY_DIR, exist_ok=True)

# ===== GLOBAL STATE =====
auto_mode = False
auto_limit = 64  # Higher limit for longer multi-step tasks
sudo_mode = False
trusted_tools = False

last_actions = []
last_hashes = []
tool_call_history = []  # List of {'tool': str, 'args': dict, 'result': str, 'success': bool, 'step': int}

# ===== SECURITY =====
def safe_path(path):
    # If path is absolute, check it directly
    if os.path.isabs(path):
        full = os.path.abspath(path)
    else:
        # If relative, join with workspace
        # But handle the case where path starts with "workspace/"
        if path == "workspace":
            # "workspace" means the workspace root
            full = os.path.abspath(WORKSPACE)
        elif path.startswith("workspace/"):
            # Treat "workspace/" as the root, so "workspace/snake_game" becomes "snake_game"
            path = path[10:]  # Remove "workspace/" prefix
            full = os.path.abspath(os.path.join(WORKSPACE, path))
        else:
            full = os.path.abspath(os.path.join(WORKSPACE, path))

    # Allow access to workspace and user's home directory
    allowed_paths = [
        os.path.abspath(WORKSPACE),
        os.path.expanduser("~/")
    ]

    if any(full.startswith(allowed) for allowed in allowed_paths):
        return full

    if not sudo_mode:
        return None
    return full

# ===== TOOLS =====
def read_file(path):
    p = safe_path(path)
    if not p: return "DENIED"
    try: return open(p).read()
    except Exception as e: return str(e)

def write_file(path, content):
    p = safe_path(path)
    if not p: return "DENIED"
    try:
        with open(p, "w") as f: f.write(content)
        return "ok"
    except Exception as e: return str(e)

def make_dir(path):
    p = safe_path(path)
    if not p: return "DENIED"
    try:
        os.makedirs(p, exist_ok=True)
        return "ok"
    except Exception as e:
        return str(e)

def list_dir(path):
    p = safe_path(path)
    if not p: return "DENIED"
    return os.listdir(p)

def web_search(query):
    try:
        with DDGS() as ddgs:
            return [r["title"] for r in ddgs.text(query, max_results=5)]
    except Exception as e:
        return str(e)

def filesystem(action, path, content=None):
    """Unified filesystem tool for create_dir, read_file, write_file, list_dir"""
    if action == "create_dir":
        return make_dir(path)
    elif action == "read_file":
        return read_file(path)
    elif action == "write_file":
        return write_file(path, content or "")
    elif action == "list_dir":
        return list_dir(path)
    else:
        return f"Unknown filesystem action: {action}"

TOOLS = {
    "web_search": web_search,
    "filesystem": filesystem,
}

# ===== TOOL VALIDATION =====
def parse_tool_call(text):
    import json
    import re

    def extract_json_objects(s):
        start = None
        depth = 0
        in_string = False
        escape = False

        for i, ch in enumerate(s):
            if escape:
                escape = False
                continue
            if ch == "\\":
                escape = True
                continue
            if ch == '"':
                in_string = not in_string
                continue
            if in_string:
                continue

            if ch == "{" and start is None:
                start = i
                depth = 1
                continue
            if ch == "{" and start is not None:
                depth += 1
                continue
            if ch == "}" and start is not None:
                depth -= 1
                if depth == 0:
                    yield s[start:i+1]
                    start = None

    for candidate in extract_json_objects(text):
        try:
            data = json.loads(candidate)
        except json.JSONDecodeError:
            # Try to fix common issues: unescaped newlines, tabs, etc in content
            try:
                # Replace actual newlines/tabs/returns with escaped versions
                fixed = candidate.replace('\\\n', '\n')  # Undo double escaping first
                fixed = fixed.replace('\n', '\\n').replace('\r', '\\r').replace('\t', '\\t')
                data = json.loads(fixed)
            except (json.JSONDecodeError, Exception):
                continue

        if isinstance(data, dict) and "tool" in data and data["tool"] in TOOLS:
            if "args" in data and isinstance(data["args"], dict):
                return data
            elif "args" not in data:
                return data

    return None

# ===== PERMISSION =====
def confirm_tool(tool_name, args):
    global trusted_tools
    if trusted_tools:
        return True

    print(f"\n[TOOL REQUEST] {tool_name} {args}")
    choice = input("Approve? (y/n/always): ")

    if choice == "always":
        trusted_tools = True
        return True
    return choice == "y"

# ===== MEMORY =====
def memory_write(file, content, limit=2000):
    path = os.path.join(MEMORY_DIR, file)
    old = ""
    if os.path.exists(path):
        old = open(path).read()[-limit:]
    with open(path, "w") as f:
        f.write(old + "\n" + content)

def compress_tool_history():
    global tool_call_history
    if len(tool_call_history) > 20:
        # Keep last 10 successes and last 5 failures
        successes = [h for h in tool_call_history if h['success']][-10:]
        failures = [h for h in tool_call_history if not h['success']][-5:]
        tool_call_history = successes + failures

# ===== LLM =====
def call_llm(messages, retries=3):
    headers = {"Content-Type": "application/json"}
    if LM_KEY:
        headers["Authorization"] = f"Bearer {LM_KEY}"

    payload = {
        "model": MODEL,
        "messages": messages,
        "temperature": 0.7
    }

    for attempt in range(retries):
        try:
            r = requests.post(LM_URL, headers=headers, json=payload, timeout=120)
            r.raise_for_status()
            return r.json()["choices"][0]["message"]["content"]
        except requests.exceptions.Timeout:
            if attempt < retries - 1:
                print(f"[LLM] Timeout on attempt {attempt + 1}, retrying...")
                time.sleep(2 ** attempt)  # Exponential backoff
                continue
            return (
                f"ERROR: Request timed out after {120}s on all {retries} attempts.\n"
                f"LLM endpoint: {LM_URL}\n"
                "Consider increasing timeout or checking server status."
            )
        except requests.exceptions.RequestException as e:
            if attempt < retries - 1:
                print(f"[LLM] Network error on attempt {attempt + 1}: {e}, retrying...")
                time.sleep(2 ** attempt)
                continue
            return (
                f"ERROR: {e}\n"
                f"Unable to reach the LLM endpoint: {LM_URL}\n"
                "Set HERETIC_LM_URL or start your local model server.\n"
                "Example: export HERETIC_LM_URL=http://127.0.0.1:1234/v1/chat/completions"
            )
        except (ValueError, KeyError) as e:
            body = getattr(r, "text", "")
            return f"ERROR: unexpected response from LLM endpoint: {e}\n{body}"

    return "ERROR: All retry attempts failed."

# ===== TASK DETECTION =====
def is_coding_task(text):
    keywords = [
        "build", "create", "write code", "fix", "debug", "script", "program",
        "make", "develop", "implement", "code", "write", "generate", "setup",
        "install", "download", "venv", "virtualenv", "environment"
    ]
    return any(k in text.lower() for k in keywords)

# ===== LOOP SAFETY =====
def is_repeating(action):
    global last_actions
    last_actions.append(action)
    if len(last_actions) > 32:  # Higher window for complex tasks
        last_actions.pop(0)

    # Allow more repetitions for read-only operations
    if "list_dir" in action or "read_file" in action:
        return last_actions.count(action) > 32  # Very lenient for reads
    else:
        return last_actions.count(action) > 8  # More reasonable for writes/modifications

def is_stuck(response):
    h = hashlib.md5(response.encode()).hexdigest()
    last_hashes.append(h)
    if len(last_hashes) > 32:  # Higher window
        last_hashes.pop(0)
    return last_hashes.count(h) > 10  # Allow more repeated responses before stopping

def is_error_loop(response):
    global last_actions
    if "ERROR:" in response:
        last_actions.append("error")
        if len(last_actions) > 3:
            last_actions.pop(0)
        return last_actions.count("error") > 2
    return False

def run_agent(task, messages):
    print("\n[AGENT MODE ENGAGED]")
    # In agent mode, automatically trust tools to avoid confirmation prompts
    global trusted_tools
    original_trusted = trusted_tools
    trusted_tools = True
    
    consecutive_errors = 0

    try:
        for step in range(auto_limit):
            print(f"\n[AUTO STEP {step+1}/{auto_limit}]")

            # Get current workspace status for context
            try:
                workspace_status = f"Workspace contents: {list_dir('.')}"
            except:
                workspace_status = "Workspace status: unknown"

            # Get recent failures for learning
            recent_failures = [h for h in tool_call_history if not h.get('success', True)][-3:]  # Last 3 failures
            failure_summary = ""
            if recent_failures:
                failure_summary = "Recent failures to learn from:\n" + "\n".join([
                    f"- Step {h['step']}: {h.get('tool', 'No tool')} {h.get('args', h.get('response', ''))[:100]} -> {h.get('result', 'Parse failed')}"
                    for h in recent_failures
                ]) + "\nTry a slightly different approach.\n\n"

            # Vary the prompt slightly to avoid repetitive responses
            prompt_variations = [
                f"{failure_summary}Continue working on: {task}\n\nSTATUS: {workspace_status}\nStep {step+1}/{auto_limit}\n\nWhat should you do next? Create files, install dependencies, or complete the task.",
                f"{failure_summary}Keep building: {task}\n\nCURRENT STATE: {workspace_status}\nProgress: {step+1} of {auto_limit} steps\n\nTake the next concrete step - write code, set up environment, or finish.",
                f"{failure_summary}Advance the task: {task}\n\nWORKSPACE: {workspace_status}\nAt step {step+1}/{auto_limit}\n\nWhat's your next move? Code implementation, dependency setup, or completion."
            ]
            
            messages.append({
                "role":"user",
                "content": prompt_variations[step % len(prompt_variations)]
            })

            response = call_llm(messages)
            print(f"[LLM Response]: {response[:200]}..." if len(response) > 200 else f"[LLM Response]: {response}")

            if not response:
                print("[ERROR] Empty response from LLM")
                consecutive_errors += 1
                if consecutive_errors >= 3:
                    print("[STOP] Too many empty responses.")
                    break
                continue

            if "ERROR:" in response:
                consecutive_errors += 1
                print(f"[ERROR COUNT: {consecutive_errors}] {response}")
                if consecutive_errors >= 3:
                    print("[STOP] Too many consecutive errors.")
                    break
            else:
                consecutive_errors = 0

            if "TASK COMPLETE" in response.upper():
                print("\n[AGENT] Task complete.")
                memory_write("knowledge.md", f"Completed: {task}")
                break

            if is_stuck(response):
                print("[STOP] Model repeating itself (same response hash detected).")
                print(f"[DEBUG] Recent response hashes: {last_hashes[-10:]}")
                break

            tool = parse_tool_call(response)
            print(f"[Parsed Tool]: {tool}")

            if tool:
                action_sig = f"{tool['tool']}-{tool.get('args')}"
                if is_repeating(action_sig):
                    print(f"[STOP] Repeating same tool call: {action_sig}")
                    print(f"[DEBUG] Recent actions: {last_actions[-10:]}")
                    break
                print(f"[DEBUG] Recent actions: {last_actions[-10:]}")
                try:
                    result = TOOLS[tool['tool']](**tool.get('args',{}))
                    print(f"[tool:{tool['tool']}] -> {result}")
                    # Record the tool call
                    success = "ERROR" not in str(result) and str(result) not in ["DENIED", "[]"]  # Consider non-empty results as success
                    tool_call_history.append({
                        'tool': tool['tool'],
                        'args': tool.get('args', {}),
                        'result': str(result),
                        'success': success,
                        'step': step
                    })
                    compress_tool_history()  # Compress after each addition
                    # Reset response history on successful file operations to avoid false repetition detection
                    if tool["tool"] == "filesystem" and str(result) not in ["DENIED", "[]"] and "ERROR" not in str(result):
                        print("[PROGRESS] File operation successful, resetting response history")
                        last_hashes.clear()
                    # If the directory is non-empty after a list operation, allow progress
                    if tool["tool"] == "filesystem" and tool.get('args',{}).get('action') == 'list_dir' and str(result) != '[]':
                        print("[PROGRESS] Directory listing shows content, resetting response history")
                        last_hashes.clear()
                    # Handle permission denied
                    if str(result) == "DENIED":
                        print(f"\n[PERMISSION DENIED] Tool {tool['tool']} was denied access to: {tool.get('args', {})}")
                        if input("Enable sudo mode to allow this operation? (y/n): ").lower() == 'y':
                            sudo_mode = True
                            print("[SUDO MODE ENABLED]")
                            # Retry the operation
                            result = TOOLS[tool["tool"]](**tool.get("args",{}))
                            print(f"[tool:{tool['tool']}] (retry) -> {result}")
                        else:
                            result = "[DENIED] User declined to enable sudo mode"

                    messages.append({"role":"tool","content":str(result)})
                except Exception as e:
                    error_msg = f"[TOOL ERROR] {tool['tool']}: {e}"
                    print(error_msg)
                    messages.append({"role":"tool","content":error_msg})

            else:
                print(f"[No tool call found in response]")
                # Record failed tool parsing
                tool_call_history.append({
                    'response': response[:100],  # Keep first 100 chars
                    'success': False,
                    'step': step
                })
                compress_tool_history()
                # Send feedback about tool parsing failure
                tool_parse_feedback = "[PARSE ERROR] Could not parse a JSON tool call from your response. Check: 1) Newlines are escaped as \\\\n not actual newlines, 2) Quotes inside strings are escaped, 3) JSON is complete and valid."
                messages.append({"role":"assistant","content":response})
                messages.append({"role":"user","content":tool_parse_feedback})

            if "TASK COMPLETE" in response.upper():
                print("\n[AGENT] Task complete.")
                memory_write("knowledge.md", f"Completed: {task}")
                break

    except Exception as e:
        print(f"[AGENT ERROR] Unexpected error in agent loop: {e}")
        import traceback
        traceback.print_exc()
    
    # Restore original trusted_tools setting
    trusted_tools = original_trusted
    print("\n[AGENT STOPPED] Reached limit or safety condition.")
    print(f"[SUMMARY] Completed {min(step+1, auto_limit)} steps, consecutive errors: {consecutive_errors}")
    try:
        workspace_contents = list_dir(".")
        print(f"[SUMMARY] Workspace contents: {workspace_contents}")
    except:
        print("[SUMMARY] Could not list workspace contents")

# ===== MAIN =====
def main():
    global auto_mode, auto_limit, sudo_mode

    messages = [{
        "role":"system",
        "content":"""You are Heretic, a helpful AI assistant with access to tools.

Available tools:
- filesystem: Unified file operations
  * {"tool":"filesystem","args":{"action":"create_dir","path":"path/to/dir"}}
  * {"tool":"filesystem","args":{"action":"read_file","path":"path/to/file"}}
  * {"tool":"filesystem","args":{"action":"write_file","path":"path/to/file","content":"text"}}
  * {"tool":"filesystem","args":{"action":"list_dir","path":"path/to/dir"}}
- web_search: Search the web
  * {"tool":"web_search","args":{"query":"search terms"}}

Rules:
- Use JSON tool calls ONLY when needed for file operations or web search.
- Format strictly: {"tool":"name","args":{...}}
- CRITICAL: In JSON strings, ALWAYS escape special characters correctly:
  * Use \\n for newlines (NOT actual newline characters)
  * Use \\t for tabs
  * Use \\" for quotes inside strings
  * Use \\\\ for backslashes
- Example: {"tool":"filesystem","args":{"action":"write_file","path":"code.py","content":"def foo():\\n    return 42"}}
- For coding tasks, use filesystem tool to create and modify files.
- Work within the sandboxed workspace directory.
- Use simple relative paths like "snake_game/" - do not include "workspace/" in the path.
- The workspace root is your working directory - just use filenames or folder names directly.
- Otherwise respond normally.
- In agent mode: iterate toward TASK COMPLETE.
- Be precise with file paths.
- Avoid repeating the same tool calls.
- Check your work by listing directories or reading files you create.
"""
    }]

    while True:
        try:
            cmd = input("<Heretic> ")
        except KeyboardInterrupt:
            print("\n[EXIT] Interrupted by user.")
            break

        if cmd == "exit":
            break

        elif cmd == "reset":
            global last_actions, last_hashes, tool_call_history
            last_actions = []
            last_hashes = []
            tool_call_history = []
            print("[RESET] Loop safety state and tool history cleared.")
            continue

        elif cmd.startswith("auto limit"):
            auto_limit = int(cmd.split()[-1])
            print(f"[auto limit = {auto_limit}]")
            continue

        elif cmd == "sudo allow":
            if input("Confirm (yes/no): ") == "yes":
                sudo_mode = True
            continue

        # ===== MODE DECISION =====
        if is_coding_task(cmd):
            run_agent(cmd, messages)
            continue

        # ===== NORMAL CHAT =====
        print("[thinking...]")
        messages.append({"role":"user","content":cmd})
        response = call_llm(messages)

        tool = parse_tool_call(response)

        if tool:
            if confirm_tool(tool["tool"], tool.get("args",{})):
                try:
                    result = TOOLS[tool["tool"]](**tool.get("args",{}))
                    print(f"[tool:{tool['tool']}] -> {result}")

                    # Handle permission denied
                    if str(result) == "DENIED":
                        print(f"\n[PERMISSION DENIED] Tool {tool['tool']} was denied access to: {tool.get('args', {})}")
                        if input("Enable sudo mode to allow this operation? (y/n): ").lower() == 'y':
                            sudo_mode = True
                            print("[SUDO MODE ENABLED]")
                            # Retry the operation
                            result = TOOLS[tool["tool"]](**tool.get("args",{}))
                            print(f"[tool:{tool['tool']}] (retry) -> {result}")
                        else:
                            result = "[DENIED] User declined to enable sudo mode"

                    messages.append({"role":"tool","content":str(result)})
                except Exception as e:
                    error_msg = f"[TOOL ERROR] {tool['tool']}: {e}"
                    print(error_msg)
                    messages.append({"role":"tool","content":error_msg})
            else:
                print("[DENIED]")
                messages.append({"role":"tool","content":"[DENIED] Tool use not approved"})
        else:
            print(response)
            messages.append({"role":"assistant","content":response})

if __name__ == "__main__":
    main()
