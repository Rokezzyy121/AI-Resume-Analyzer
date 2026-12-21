import os
from flask import Flask, render_template
from dotenv import load_dotenv

# Load environment variables from .env file
load_dotenv()

# Initialize Flask application
app = Flask(__name__)

# Configure application secrets and settings
# Secret key must come from an environment variable outside local development
app.secret_key = os.environ.get("SECRET_KEY", "dev-secret-key-change-in-prod")

# Configure maximum file upload size (16 MB limit)
app.config["MAX_CONTENT_LENGTH"] = 16 * 1024 * 1024


@app.errorhandler(413)
def request_entity_too_large(error):
    """Handle uploads exceeding MAX_CONTENT_LENGTH."""
    return "Uploaded file exceeds the maximum allowed limit of 16MB.", 413


@app.route("/")
def home():
    """Homepage route confirming the application is running."""
    return render_template("index.html")


if __name__ == "__main__":
    # Control debug mode via environment variable (default: False for security)
    debug_mode = os.environ.get("FLASK_DEBUG", "0").lower() in ("1", "true", "yes")
    app.run(host="127.0.0.1", port=5000, debug=debug_mode)
