"""Compatibility entry point for the standalone cover command."""
import argparse

from backend import cover

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=cover.__doc__)
    cover.add_arguments(parser)
    cover.generate(parser.parse_args(), parser)
