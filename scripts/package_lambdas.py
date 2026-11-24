import argparse
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile


def main():
    parser = argparse.ArgumentParser(description="Package the src modules for Lambda.")
    parser.add_argument("output", type=Path, help="New ZIP file to create")
    args = parser.parse_args()
    source = Path(__file__).resolve().parent.parent / "src"

    with ZipFile(args.output, mode="x", compression=ZIP_DEFLATED) as archive:
        for module in sorted(source.glob("*.py")):
            archive.write(module, arcname=str(Path("src") / module.name))

    print(f"Created {args.output}")


if __name__ == "__main__":
    main()
