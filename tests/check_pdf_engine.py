"""Check a PDF engine of your own: what pdfpage.set_engine() needs of it for
PDF pages to work as images.

    python3 tests/check_pdf_engine.py mypackage.mymodule:MyEngine

The engine class is made with no arguments and handed to set_engine(). The
checks are the ones LinuxZPL's own tests run on poppler-utils
(pdf_engine_checks.py), on PDFs drawn with reportlab: pages measured,
placed and drawn at their actual size, turned, cropped, chosen, replaced,
saved and reopened, and damaged or locked ones refused. Without an
argument, poppler-utils (zplcore.pdfpage:Poppler) is checked.

Prints a line for each check and exits 1 if any failed."""
import importlib
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.dirname(HERE), HERE, os.getcwd()]

from zplcore import pdfpage  # noqa: E402
import pdf_engine_checks  # noqa: E402


def main(argv):
    if len(argv) > 2 or (len(argv) == 2 and ':' not in argv[1]):
        print(__doc__)
        return 2
    module_name, _, class_name = (argv[1] if len(argv) == 2
                                  else 'zplcore.pdfpage:Poppler').partition(':')
    engine = getattr(importlib.import_module(module_name), class_name)()
    failed = []

    def check(name, ok, extra=""):
        print(("PASS " if ok else "FAIL ") + name + ((" -- " + str(extra)) if extra else ""))
        if not ok:
            failed.append(name)

    pdfpage.set_engine(engine)
    if not pdfpage.available():
        print(f"FAIL {class_name}.available() is False: {pdfpage.missing_message()}")
        return 1
    with tempfile.TemporaryDirectory(prefix="linuxzpl-engine-") as folder:
        pdf_engine_checks.run(check, folder, class_name)
    print()
    print(f"{len(failed)} FAILED" if failed else "ALL CHECKS PASSED")
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))
