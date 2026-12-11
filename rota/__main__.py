"""`python -m rota` opens the window; `--browser` uses the web browser instead;
other arguments run the command line (see rota/cli.py)."""
import sys


def run() -> int:
    arguments = sys.argv[1:]
    if arguments and arguments != ["--browser"]:
        from rota.cli import main
        return main(arguments)
    from rota.app.desktop import main as app
    return app(browser=bool(arguments))


if __name__ == "__main__":
    sys.exit(run())
