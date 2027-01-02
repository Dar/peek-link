from pathlib import Path

import truststore

# Trust the OS certificate store, so HTTPS scanning by antivirus or a proxy
# doesn't break certificate verification. Must run before requests is imported.
truststore.inject_into_ssl()

import requests
from dotenv import load_dotenv
from flask import Flask, request, jsonify

from permissions import PreviewError
from scraper import scrape_article
from summarizer import summarize


load_dotenv(Path(__file__).with_name(".env"))

MAX_CONTEXT_LENGTH = 1000

app = Flask(__name__)

app.config["MAX_CONTENT_LENGTH"] = 16 * 1024


def failure(code, message, status):
    return jsonify({
        "success": False,
        "code": code,
        "error": message
    }), status


@app.route("/", methods=["GET"])
def home():

    return jsonify({
        "application": "PeekLink",
        "status": "running"
    })


@app.route("/api/summary", methods=["POST"])
def get_summary():

    data = request.get_json(silent=True)

    if not isinstance(data, dict):
        return failure("INVALID_URL", "Invalid JSON request", 400)

    url = data.get("url")

    if not isinstance(url, str) or not url.strip():
        return failure("INVALID_URL", "URL is required", 400)

    # The paragraph around the link, used to explain why the article matters
    context = data.get("context", "")

    if not isinstance(context, str) or len(context) > MAX_CONTEXT_LENGTH:
        return failure("INVALID_URL", "Context is too long or not text", 400)

    try:
        article = scrape_article(url.strip())

        result = summarize(
            article["title"],
            article["text"],
            context
        )

        return jsonify({
            "success": True,
            "title": article["title"],
            "summary": result["summary"],
            "relevance": result["relevance"],
            "source_url": article["source_url"],
            "license": article["license"]
        }), 200

    except PreviewError as error:

        return failure(error.code, error.message, error.http_status)

    except (requests.RequestException, OSError):

        return failure("FETCH_FAILED", "Unable to retrieve webpage", 502)

    except Exception:

        app.logger.exception("Summary generation failed")

        return failure("FETCH_FAILED", "An unexpected error occurred", 500)


if __name__ == "__main__":

    app.run(
        host="127.0.0.1",
        port=5000,
        debug=False
    )
