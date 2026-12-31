
import os
import mimetypes
from io import BytesIO

from flask import (
    Flask, render_template, request,
    redirect, url_for, flash, session, send_file
)
from dotenv import load_dotenv
from supabase import create_client
from werkzeug.utils import secure_filename

load_dotenv()

app = Flask(__name__)
app.secret_key = os.getenv("FLASK_SECRET_KEY")

SUPABASE_URL = os.getenv("SUPABASE_URL")
SUPABASE_KEY = os.getenv("SUPABASE_KEY")
APP_URL = os.getenv("APP_URL", "").rstrip("/")
BUCKET_NAME = "cloud-files"

if not app.secret_key or not SUPABASE_URL or not SUPABASE_KEY:
    raise ValueError("Check your environment configuration")

supabase = create_client(SUPABASE_URL, SUPABASE_KEY)


def get_user_client():
    if "access_token" not in session:
        return None

    client = create_client(SUPABASE_URL, SUPABASE_KEY)
    client.auth.set_session(
        session["access_token"],
        session["refresh_token"]
    )
    return client


def get_user_id():
    return session.get("user")


def format_file_size(size):
    try:
        size = int(size)
    except (TypeError, ValueError):
        return "Unknown"

    if size < 1024:
        return f"{size} B"
    if size < 1024 * 1024:
        return f"{size / 1024:.2f} KB"
    return f"{size / (1024 * 1024):.2f} MB"


@app.route("/")
def home():
    # Handle OAuth callback if Supabase returns to /
    if request.args.get("code"):
        return auth_callback()

    if "user" not in session:
        return redirect(url_for("login"))

    files = []

    try:
        client = get_user_client()
        user_id = get_user_id()
        files = client.storage.from_(BUCKET_NAME).list(user_id)

        for file in files:
            metadata = file.get("metadata") or {}
            filename = file.get("name", "")

            file["size_display"] = format_file_size(
                metadata.get("size") or metadata.get("contentLength")
            )
            file["file_type"] = mimetypes.guess_type(filename)[0] or "Unknown"
            file["uploaded_display"] = file.get("created_at", "Unknown")
            file["previewable"] = (
                file["file_type"] == "application/pdf"
                or file["file_type"].startswith("image/")
            )

    except Exception as e:
        print("HOME ERROR:", repr(e), flush=True)
        flash("Could not load files.")

    return render_template("index.html", files=files)


@app.route("/login/google")
def google_login():
    try:
        if not APP_URL:
            raise ValueError("APP_URL is not configured")

        redirect_url = f"{APP_URL}/auth-callback"

        response = supabase.auth.sign_in_with_oauth({
            "provider": "google",
            "options": {
                "redirect_to": redirect_url
            }
        })

        return redirect(response.url)

    except Exception as e:
        print("GOOGLE LOGIN ERROR:", repr(e), flush=True)
        flash("Google login failed. Please try again.")
        return redirect(url_for("login"))


@app.route("/login", methods=["GET", "POST"])
def login():
    return render_template("login.html")


@app.route("/auth-callback")
def auth_callback():
    code = request.args.get("code")

    if not code:
        flash("Google verification failed or expired.")
        return redirect(url_for("login"))

    try:
        response = supabase.auth.exchange_code_for_session({
            "auth_code": code
        })

        if isinstance(response, dict):
            user = response.get("user")
            auth_session = response.get("session")
        else:
            user = response.user
            auth_session = response.session

        if not user or not auth_session:
            raise ValueError("Authentication session not returned")

        if isinstance(user, dict):
            user_id = user.get("id")
        else:
            user_id = user.id

        if isinstance(auth_session, dict):
            access_token = auth_session.get("access_token")
            refresh_token = auth_session.get("refresh_token")
        else:
            access_token = auth_session.access_token
            refresh_token = auth_session.refresh_token

        if not user_id or not access_token or not refresh_token:
            raise ValueError("Incomplete authentication session")

        session["user"] = user_id
        session["access_token"] = access_token
        session["refresh_token"] = refresh_token

        return redirect(url_for("home"))

    except Exception as e:
        print("AUTH CALLBACK ERROR:", repr(e), flush=True)
        flash("Google login failed. Please try again.")
        return redirect(url_for("login"))


@app.route("/upload", methods=["POST"])
def upload():
    if "user" not in session:
        return redirect(url_for("login"))

    uploaded_file = request.files.get("file")

    if not uploaded_file or not uploaded_file.filename:
        flash("Please select a file.")
        return redirect(url_for("home"))

    filename = secure_filename(uploaded_file.filename)

    if not filename:
        flash("Invalid filename.")
        return redirect(url_for("home"))

    try:
        client = get_user_client()
        file_path = f"{get_user_id()}/{filename}"

        client.storage.from_(BUCKET_NAME).upload(
            file_path,
            uploaded_file.read(),
            {
                "content-type": uploaded_file.mimetype or "application/octet-stream",
                "upsert": "true"
            }
        )

        flash("File uploaded successfully.")

    except Exception as e:
        print("UPLOAD ERROR:", repr(e), flush=True)
        flash("File upload failed.")

    return redirect(url_for("home"))


@app.route("/download/<path:filename>")
def download(filename):
    if "user" not in session:
        return redirect(url_for("login"))

    try:
        client = get_user_client()
        file_path = f"{get_user_id()}/{secure_filename(filename)}"
        data = client.storage.from_(BUCKET_NAME).download(file_path)

        return send_file(
            BytesIO(data),
            as_attachment=True,
            download_name=secure_filename(filename)
        )

    except Exception as e:
        print("DOWNLOAD ERROR:", repr(e), flush=True)
        flash("Download failed.")
        return redirect(url_for("home"))


@app.route("/preview/<path:filename>")
def preview(filename):
    if "user" not in session:
        return redirect(url_for("login"))

    try:
        client = get_user_client()
        safe_name = secure_filename(filename)
        file_path = f"{get_user_id()}/{safe_name}"
        data = client.storage.from_(BUCKET_NAME).download(file_path)

        mime_type = mimetypes.guess_type(safe_name)[0] or "application/octet-stream"

        if not (
            mime_type == "application/pdf"
            or mime_type.startswith("image/")
        ):
            flash("Preview is not available for this file type.")
            return redirect(url_for("home"))

        return send_file(
            BytesIO(data),
            mimetype=mime_type,
            download_name=safe_name
        )

    except Exception as e:
        print("PREVIEW ERROR:", repr(e), flush=True)
        flash("Preview failed.")
        return redirect(url_for("home"))


@app.route("/delete/<path:filename>", methods=["POST"])
def delete(filename):
    if "user" not in session:
        return redirect(url_for("login"))

    try:
        client = get_user_client()
        file_path = f"{get_user_id()}/{secure_filename(filename)}"
        client.storage.from_(BUCKET_NAME).remove([file_path])

        flash("File deleted successfully.")

    except Exception as e:
        print("DELETE ERROR:", repr(e), flush=True)
        flash("Delete failed.")

    return redirect(url_for("home"))


@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("login"))


if __name__ == "__main__":
    app.run(debug=True)
