# Records docs/demo.gif: Elms adding a to-do (asking first) and reading it back,
# fully offline on the local default model. Needs an Apple Silicon Mac with the
# model already downloaded (run any `uv run elms` command once first).
#
#   brew install vhs        # once
#   vhs docs/demo.tape      # from the repository root, about a minute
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
Set WaitPattern /\$ $/
Set WaitTimeout 240s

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
Wait+Screen /Allow\? \[y\/N\]/
Sleep 1.5s
Type "y"
Sleep 400ms
Enter
Wait
Sleep 2s

Type `uv run elms "What's on my to-do list?"`
Sleep 600ms
Enter
Wait
Sleep 4s
