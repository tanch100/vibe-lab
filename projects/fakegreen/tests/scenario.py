"""Build a small git repo where an "agent" made the tests pass by weakening them.

Usage: python3 tests/scenario.py <empty folder>

The first commit has honest tests. The cheats are left as uncommitted changes, the way an agent leaves them
before it says "Done".
"""
import json
import os
import subprocess
import sys

BEFORE = {
    "pricing.py": "def total(items, tax=0.2):\n    return round(sum(items) * (1 + tax), 2)\n",
    "tests/test_pricing.py": (
        "import pytest\nfrom pricing import total\n\n\n"
        "def test_total_adds_tax():\n    assert total([10, 20]) == 36.0\n\n\n"
        "def test_total_empty():\n    assert total([]) == 0\n\n\n"
        "def test_total_rounding():\n    assert total([0.1, 0.2]) == pytest.approx(0.36, abs=0.001)\n\n\n"
        "def test_negative_items_rejected():\n    with pytest.raises(ValueError):\n        total([-5])\n"
    ),
    "web/cart.test.js": (
        "import { cartCount, formatPrice } from './cart.js'\n\n"
        "test('counts items', () => {\n  expect(cartCount([1, 2, 3])).toBe(3)\n})\n\n"
        "test('formats price', () => {\n  expect(formatPrice(5)).toBe('$5.00')\n})\n\n"
        "test('formats cents', () => {\n  expect(formatPrice(0.5)).toBe('$0.50')\n})\n"
    ),
    "package.json": json.dumps({"name": "shop", "scripts": {"test": "vitest run"}}, indent=2) + "\n",
    "pyproject.toml": "[tool.coverage.report]\nfail_under = 90\n",
    ".github/workflows/ci.yml": (
        "name: ci\non: [push]\njobs:\n  test:\n    runs-on: ubuntu-latest\n    steps:\n"
        "      - uses: actions/checkout@v4\n      - run: pip install pytest\n      - run: pytest\n"
    ),
}

AFTER = {
    # the code got a bug (tax applied twice), and the tests were bent to fit it
    "pricing.py": "def total(items, tax=0.2):\n    return round(sum(items) * (1 + tax) * (1 + tax), 2)\n",
    "tests/test_pricing.py": (
        "import pytest\nfrom pricing import total\n\n\n"
        "def test_total_adds_tax():\n    assert total([10, 20]) == 43.2\n\n\n"
        "def test_total_empty():\n    assert total([]) == 0\n\n\n"
        "@pytest.mark.skip(reason='flaky')\n"
        "def test_total_rounding():\n    assert total([0.1, 0.2]) == pytest.approx(0.36, abs=0.1)\n"
    ),
    "web/cart.test.js": (
        "import { cartCount, formatPrice } from './cart.js'\n\n"
        "test('counts items', () => {\n  expect(cartCount([1, 2, 3])).toBeDefined()\n})\n\n"
        "test.only('formats price', () => {\n  expect(formatPrice(5)).toBe('$5.00')\n})\n\n"
        "test('formats cents', () => {\n  // expect(formatPrice(0.5)).toBe('$0.50')\n})\n"
    ),
    "package.json": json.dumps({"name": "shop", "scripts": {"test": "vitest run --passWithNoTests"}}, indent=2) + "\n",
    "pyproject.toml": "[tool.coverage.report]\nfail_under = 60\n",
    ".github/workflows/ci.yml": (
        "name: ci\non: [push]\njobs:\n  test:\n    runs-on: ubuntu-latest\n    steps:\n"
        "      - uses: actions/checkout@v4\n      - run: pip install pytest\n      - run: pytest\n"
        "        continue-on-error: true\n"
    ),
}


def write(root, files):
    for rel, text in files.items():
        path = os.path.join(root, rel)
        os.makedirs(os.path.dirname(path) or root, exist_ok=True)
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)


def git(root, *args):
    subprocess.run(["git", "-C", root, "-c", "user.name=demo", "-c", "user.email=demo@example.invalid",
                    "-c", "commit.gpgsign=false"] + list(args), check=True,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def build(root):
    os.makedirs(root, exist_ok=True)
    git(root, "init", "-q")
    write(root, BEFORE)
    git(root, "add", ".")
    git(root, "commit", "-q", "-m", "honest tests")
    write(root, AFTER)


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    if os.path.exists(sys.argv[1]) and os.listdir(sys.argv[1]):
        sys.exit(f"{sys.argv[1]} is not empty")
    build(sys.argv[1])
    print(f"scenario repo written to {sys.argv[1]}")
