"""One command to prepare everything: clean data -> analysis -> train model."""
import sys
import traceback

from src import analysis, data_processing, train_model


def main():
    steps = [("1/3 Cleaning data", data_processing.run),
             ("2/3 Analysing data", analysis.run),
             ("3/3 Training models", train_model.run)]
    for title, fn in steps:
        print("\n" + "=" * 60 + f"\n{title}\n" + "=" * 60)
        try:
            fn()
        except (FileNotFoundError, ValueError) as e:
            print(f"\nSTOPPED: {e}")
            sys.exit(1)
        except Exception:
            traceback.print_exc()
            sys.exit(1)
    print("\nDone. Now run:  python -m streamlit run app.py")


if __name__ == "__main__":
    main()
