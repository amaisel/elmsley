# Records docs/demo.gif: Elms adds a to-do, reads the list back, and asks
# before marking it done, fully offline on the local default model. Needs an
# Apple Silicon Mac with the model already downloaded (run any `uv run elms`
# command once first).
#
#   brew install vhs        # once
#   vhs docs/demo.tape      # from the repository root; a few minutes, since
#                           # the model runs in real time
#
# The demo runs in a throwaway HOME, so it never touches your real to-do list,
# config or accounts. The model cache stays where it is.

Output docs/demo.gif

Set Shell "bash"
Set FontSize 18
Set Width 1200
Set Height 640
Set Padding 24
Set TypingSpeed 35ms
Set WaitPattern /\$\s*$/
Set WaitTimeout 400s
# If the GIF runs long, uncomment to play it back faster:
# Set PlaybackSpeed 2

Hide
Type "export HF_HOME=${HF_HOME:-$HOME/.cache/huggingface} UV_CACHE_DIR=${UV_CACHE_DIR:-$HOME/.cache/uv} UV_PYTHON_INSTALL_DIR=${UV_PYTHON_INSTALL_DIR:-$HOME/.local/share/uv/python}"
Enter
Type "export HOME=$(mktemp -d) PS1='$ ' && uv run elms --help >/dev/null && clear"
Enter
Wait
Show

Sleep 500ms
Type `uv run elms "Add a to-do to book the caterer tasting by Friday"`
Sleep 600ms
Enter
Wait
Sleep 2s

Type `uv run elms "What's on my to-do list?"`
Sleep 600ms
Enter
Wait
Sleep 3s

# Completing a to-do is a write, so at the default autonomy Elms asks first.
Type `uv run elms "Mark the caterer tasting as done"`
Sleep 600ms
Enter
Wait+Screen /Allow\? \[y\/N\]/
Sleep 1.5s
Type "y"
Sleep 400ms
Enter
Wait
Sleep 4s
