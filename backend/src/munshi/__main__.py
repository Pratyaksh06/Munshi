from munshi.cli import main

if __name__ == "__main__":  # a spawned PDF worker re-imports this module; it must not re-run
    raise SystemExit(main())
