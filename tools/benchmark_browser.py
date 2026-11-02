"""Measure public JavaScript discovery in the isolated browser image."""
import argparse
import json

from browser_runtime import render_public_page


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('url')
    result = render_public_page(parser.parse_args().url)
    result.pop('html')
    print(json.dumps(result, ensure_ascii=False))
