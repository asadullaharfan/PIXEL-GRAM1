
import streamlit as st
import firebase_admin
from firebase_admin import credentials, firestore, storage, auth as admin_auth
from firebase_admin import firestore as fs
from streamlit_javascript import st_javascript
import requests
import json
import hashlib
import uuid
from datetime import datetime, timezone
from urllib.parse import quote
from pathlib import Path

# -------------------------------------------------
# PAGE + AESTHETIC THEME
# -------------------------------------------------
st.set_page_config(
    page_title="PixelGram",
    page_icon="✦",
    layout="wide",
    initial_sidebar_state="collapsed"
)

st.markdown("""
<style>
@import url('https://fonts.googleapis.com/css2?family=DM+Sans:wght@400;500;600;700;800&family=Space+Grotesk:wght@500;600;700&display=swap');
html, body, [class*="css"] {font-family:'DM Sans',sans-serif;}
.stApp {
 background: radial-gradient(circle at 8% 0%, #25204a 0%, transparent 30%),
             radial-gradient(circle at 95% 12%, #102b50 0%, transparent 28%),
             #090b16;
 color:#f5f5ff;
}
.block-container {max-width:1100px;padding-top:1.5rem;padding-bottom:4rem;}
h1,h2,h3 {font-family:'Space Grotesk',sans-serif;color:#f5f5ff;}
.pg-logo {font-family:'Space Grotesk';font-size:2.45rem;font-weight:800;
 letter-spacing:-2px;color:#fff;margin-bottom:0;}
.pg-sub {color:#a5abc4;margin-top:-4px;margin-bottom:25px;}
.pg-card {background:linear-gradient(145deg,#171b31,#111528);
 border:1px solid #2b3150;border-radius:20px;padding:20px;margin-bottom:16px;}
.pg-muted {color:#a5abc4;font-size:.9rem;}
.pg-pill {display:inline-block;padding:6px 12px;border-radius:30px;
 background:#28214a;color:#c7b4ff;font-size:.8rem;}
div.stButton>button {background:linear-gradient(100deg,#8b5cf6,#477df4);
 color:white;border:0;border-radius:12px;font-weight:700;min-height:42px;}
div.stButton>button:hover {border:1px solid #bca5ff;color:white;}
.stTextInput input,.stTextArea textarea,.stSelectbox div[data-baseweb="select"] {
 background:#171c32!important;color:white!important;border:1px solid #303858!important;
 border-radius:12px!important;
}
.stTabs [data-baseweb="tab-list"] {gap:10px;background:#111528;border-radius:14px;padding:8px;}
.stTabs [data-baseweb="tab"] {color:#b8bfd9;}
img {border-radius:14px;}
hr {border-color:#2a3150;}
footer {visibility:hidden;}
</style>
""", unsafe_allow_html=True)

# -------------------------------------------------
# FIREBASE INITIALIZATION
# -------------------------------------------------
def get_firebase():
    if "firebase" not in st.secrets or "firebase_service_account" not in st.secrets:
        return None, None, None

    try:
        cfg = dict(st.secrets["firebase"])
        service_account = dict(st.secrets["firebase_service_account"])

        if not firebase_admin._apps:
            cred = credentials.Certificate(service_account)
            firebase_admin.initialize_app(
                cred,
                {
                    "storageBucket": cfg["storage_bucket"]
                }
            )

        return (
            firestore.client(),
            storage.bucket(),
            cfg["web_api_key"]
        )
    except Exception as exc:
        st.error(f"Firebase configuration problem: {exc}")
        return None, None, None


db, bucket, WEB_API_KEY = get_firebase()

# -------------------------------------------------
# HELPERS
# -------------------------------------------------
def auth_request(endpoint, payload):
    url = (
        f"https://identitytoolkit.googleapis.com/v1/"
        f"accounts:{endpoint}?key={WEB_API_KEY}"
    )
    response = requests.post(url, json=payload, timeout=25)
    data = response.json()

    if response.status_code != 200:
        message = data.get("error", {}).get("message", "Authentication failed")
        raise ValueError(message.replace("_", " ").title())

    return data


def get_device_id():
    try:
        value = st_javascript("""
        (() => {
          let id = localStorage.getItem('pixelgram_device_id');
          if (!id) {
            id = crypto.randomUUID();
            localStorage.setItem('pixelgram_device_id', id);
          }
          return id;
        })()
        """, key="pixelgram_device_id")
        if isinstance(value, str) and len(value) >= 20:
            return value
    except Exception:
        pass
    return None


def claim_device(uid, device_id):
    if not device_id:
        raise ValueError(
            "Device ID load nahi hui. Browser refresh karo aur dobara try karo."
        )

    device_key = hashlib.sha256(device_id.encode()).hexdigest()
    lock_ref = db.collection("deviceLocks").document(device_key)
    transaction = db.transaction()

    @fs.transactional
    def reserve(txn):
        snap = lock_ref.get(transaction=txn)
        if snap.exists:
            if snap.to_dict().get("uid") != uid:
                raise ValueError(
                    "Is browser/device par pehle se doosra PixelGram account registered hai."
                )
        else:
            txn.create(lock_ref, {
                "uid": uid,
                "createdAt": datetime.now(timezone.utc)
            })

    reserve(transaction)


def current_user():
    return st.session_state.get("pg_user")


def save_user_profile(uid, data):
    db.collection("users").document(uid).set(data, merge=True)


def upload_image(file, uid, folder="posts"):
    extension = file.name.rsplit(".", 1)[-1].lower()
    if extension not in ("jpg", "jpeg", "png", "webp"):
        raise ValueError("Sirf JPG, PNG aur WEBP images allowed hain.")

    if file.size > 8 * 1024 * 1024:
        raise ValueError("Image 8 MB se choti honi chahiye.")

    token = str(uuid.uuid4())
    path = f"{folder}/{uid}/{uuid.uuid4()}.{extension}"
    blob = bucket.blob(path)
    blob.metadata = {"firebaseStorageDownloadTokens": token}
    blob.upload_from_file(file, content_type=file.type)
    blob.patch()

    encoded_path = quote(path, safe="")
    return (
        f"https://firebasestorage.googleapis.com/v0/b/"
        f"{bucket.name}/o/{encoded_path}?alt=media&token={token}"
    )


def get_profile(uid):
    snap = db.collection("users").document(uid).get()
    return snap.to_dict() if snap.exists else {}


def get_posts(kind=None, limit_count=50):
    query_ref = (
        db.collection("posts")
        .order_by("createdAt", direction=firestore.Query.DESCENDING)
        .limit(limit_count)
    )
    docs = list(query_ref.stream())
    items = [{"id": d.id, **d.to_dict()} for d in docs]
    if kind:
        items = [p for p in items if p.get("kind", "post") == kind]
    return items


def format_date(value):
    if not value:
        return "Just now"
    try:
        return value.strftime("%d %b %Y")
    except Exception:
        return "PixelGram"


def show_post(post, user):
    uid = user["localId"]
    owner = post.get("uid")
    likes = post.get("likes", [])
    liked = uid in likes

    st.markdown('<div class="pg-card">', unsafe_allow_html=True)
    col1, col2 = st.columns([7, 1])
    with col1:
        st.markdown(
            f"**{post.get('username', 'PixelGram User')}**  \n"
            f"<span class='pg-muted'>{format_date(post.get('createdAt'))}</span>",
            unsafe_allow_html=True
        )
    with col2:
        if owner == uid:
            if st.button("•••", key=f"delete_{post['id']}"):
                db.collection("posts").document(post["id"]).delete()
                st.rerun()

    if post.get("imageUrl"):
        st.image(post["imageUrl"], use_container_width=True)

    if post.get("caption"):
        st.write(post["caption"])

    left, middle, right = st.columns([1, 1, 4])
    with left:
        if st.button(
            f"{'♥' if liked else '♡'} {len(likes)}",
            key=f"like_{post['id']}"
        ):
            post_ref = db.collection("posts").document(post["id"])
            if liked:
                post_ref.update({"likes": fs.ArrayRemove([uid])})
            else:
                post_ref.update({"likes": fs.ArrayUnion([uid])})
            st.rerun()

    with middle:
        if st.button("Comments", key=f"comments_{post['id']}"):
            st.session_state["comment_post"] = post["id"]

    if st.session_state.get("comment_post") == post["id"]:
        st.markdown("**Comments**")
        comment_ref = (
            db.collection("posts").document(post["id"])
            .collection("comments")
        )
        for comment in comment_ref.order_by("createdAt").limit(40).stream():
            c = comment.to_dict()
            st.write(f"**{c.get('username', 'User')}:** {c.get('text', '')}")

        with st.form(f"comment_form_{post['id']}"):
            message = st.text_input("Write a comment")
            sent = st.form_submit_button("Send comment")
            if sent and message.strip():
                comment_ref.add({
                    "uid": uid,
                    "username": user.get("displayName", "User"),
                    "text": message.strip()[:500],
                    "createdAt": datetime.now(timezone.utc)
                })
                st.rerun()

    st.markdown("</div>", unsafe_allow_html=True)


# -------------------------------------------------
# LOGIN / SIGNUP
# -------------------------------------------------
def auth_screen():
    st.markdown("<p class='pg-logo'>pixel<span style='color:#9b72ff'>gram</span></p>", unsafe_allow_html=True)
    st.markdown("<p class='pg-sub'>Your moments. Your universe. ✦</p>", unsafe_allow_html=True)

    if not db or not WEB_API_KEY:
        st.markdown('<div class="pg-card">', unsafe_allow_html=True)
        st.error("Firebase configuration abhi set nahi hui.")
        st.write("`.streamlit/secrets.toml` file configure karne ke baad app run karo.")
        st.markdown("</div>", unsafe_allow_html=True)
        return

    device_id = get_device_id()
    if not device_id:
        st.info("Browser device ID initialize ho rahi hai. Page refresh karo.")
        return

    login_tab, signup_tab = st.tabs(["Log In", "Create Account"])

    with login_tab:
        with st.form("login_form"):
            email = st.text_input("Email")
            password = st.text_input("Password", type="password")
            submitted = st.form_submit_button("Log In", use_container_width=True)
            if submitted:
                try:
                    result = auth_request("signInWithPassword", {
                        "email": email.strip(),
                        "password": password,
                        "returnSecureToken": True
                    })
                    claim_device(result["localId"], device_id)
                    st.session_state["pg_user"] = result
                    st.rerun()
                except Exception as exc:
                    st.error(str(exc))

    with signup_tab:
        with st.form("signup_form"):
            username = st.text_input("Username")
            email = st.text_input("Email address", key="signup_email")
            password = st.text_input("Password (6+ characters)", type="password", key="signup_password")
            submitted = st.form_submit_button("Create PixelGram Account", use_container_width=True)

            if submitted:
                if not username.strip():
                    st.error("Username enter karo.")
                elif len(password) < 6:
                    st.error("Password kam az kam 6 characters ka hona chahiye.")
                else:
                    new_uid = None
                    try:
                        result = auth_request("signUp", {
                            "email": email.strip(),
                            "password": password,
                            "returnSecureToken": True
                        })
                        new_uid = result["localId"]
                        claim_device(new_uid, device_id)

                        profile = {
                            "uid": new_uid,
                            "username": username.strip()[:30],
                            "email": email.strip().lower(),
                            "bio": "Welcome to my PixelGram ✨",
                            "photoURL": "",
                            "followers": [],
                            "following": [],
                            "createdAt": datetime.now(timezone.utc)
                        }
                        save_user_profile(new_uid, profile)
                        result["displayName"] = username.strip()
                        st.session_state["pg_user"] = result
                        st.rerun()
                    except Exception as exc:
                        if new_uid:
                            try:
                                admin_auth.delete_user(new_uid)
                            except Exception:
                                pass
                        st.error(str(exc))


# -------------------------------------------------
# MAIN APP
# -------------------------------------------------
def main_app():
    user = current_user()
    uid = user["localId"]
    profile = get_profile(uid)
    username = profile.get("username", user.get("displayName", "PixelGram User"))

    top1, top2 = st.columns([5, 2])
    with top1:
        st.markdown(
            "<p class='pg-logo'>pixel<span style='color:#9b72ff'>gram</span></p>",
            unsafe_allow_html=True
        )
        st.markdown("<p class='pg-sub'>A little space to be yourself ✦</p>", unsafe_allow_html=True)
    with top2:
        st.write(f"Welcome, **{username}**")
        if st.button("Log Out", use_container_width=True):
            st.session_state.pop("pg_user", None)
            st.rerun()

    home, explore, create, stories, reels, my_profile = st.tabs(
        ["⌂ Home", "⌕ Explore", "＋ Create", "◉ Stories", "▷ Reels", "◎ Profile"]
    )

    with home:
        st.subheader("Your feed")
        st.caption("Moments from the PixelGram community")
        try:
            posts = get_posts("post")
            if not posts:
                st.info("Abhi koi post nahi. Create tab se pehli photo share karo.")
            for post in posts:
                show_post(post, user)
        except Exception as exc:
            st.error(f"Feed load error: {exc}")

    with explore:
        st.subheader("Explore PixelGram")
        term = st.text_input("Search users by username")
        try:
            users = db.collection("users").limit(100).stream()
            matches = []
            for doc in users:
                item = doc.to_dict()
                if doc.id != uid and term.lower() in item.get("username", "").lower():
                    matches.append((doc.id, item))

            for target_uid, item in matches:
                with st.container(border=True):
                    a, b = st.columns([4, 1])
                    with a:
                        st.write(f"**{item.get('username', 'User')}**")
                        st.caption(item.get("bio", ""))
                    with b:
                        following = profile.get("following", [])
                        label = "Following" if target_uid in following else "Follow"
                        if st.button(label, key=f"follow_{target_uid}"):
                            me_ref = db.collection("users").document(uid)
                            target_ref = db.collection("users").document(target_uid)
                            if target_uid in following:
                                me_ref.update({"following": fs.ArrayRemove([target_uid])})
                                target_ref.update({"followers": fs.ArrayRemove([uid])})
                            else:
                                me_ref.update({"following": fs.ArrayUnion([target_uid])})
                                target_ref.update({"followers": fs.ArrayUnion([uid])})
                            st.rerun()
        except Exception as exc:
            st.error(str(exc))

        st.divider()
        st.subheader("Discover posts")
        for post in get_posts("post"):
            show_post(post, user)

    with create:
        st.subheader("Create a moment")
        st.caption("Share a photo, a story or a short video.")
        kind = st.selectbox("Post type", ["post", "story", "reel"])
        caption = st.text_area("Caption", max_chars=1000)
        uploaded = st.file_uploader(
            "Choose image or video",
            type=["jpg", "jpeg", "png", "webp", "mp4", "mov"]
        )

        if uploaded:
            if uploaded.type.startswith("image/"):
                st.image(uploaded, use_container_width=True)
            else:
                st.video(uploaded)

        if st.button("Share to PixelGram", use_container_width=True):
            if not uploaded:
                st.warning("Pehle media select karo.")
            else:
                try:
                    if uploaded.type.startswith("video/"):
                        st.error("Video upload ke liye Storage video rules aur video processing setup aglay phase mein add karenge. Filhaal photo upload available hai.")
                    else:
                        with st.spinner("Uploading your moment..."):
                            image_url = upload_image(uploaded, uid)
                            db.collection("posts").add({
                                "uid": uid,
                                "username": username,
                                "imageUrl": image_url,
                                "caption": caption.strip(),
                                "kind": kind,
                                "likes": [],
                                "createdAt": datetime.now(timezone.utc)
                            })
                        st.success("Your moment has been shared!")
                        st.rerun()
                except Exception as exc:
                    st.error(f"Upload failed: {exc}")

    with stories:
        st.subheader("Stories")
        st.caption("Photo stories from the community")
        for story in get_posts("story"):
            show_post(story, user)

    with reels:
        st.subheader("Pixel Reels")
        st.caption("Short video feed")
        st.info("Video upload and playback will be enabled after the first photo-feed test. This version currently supports photo posts.")

    with my_profile:
        st.subheader("Your profile")
        new_username = st.text_input("Username", value=profile.get("username", username))
        bio = st.text_area("Bio", value=profile.get("bio", ""))
        if st.button("Save profile"):
            save_user_profile(uid, {
                "username": new_username.strip()[:30],
                "bio": bio.strip()[:160]
            })
            st.success("Profile updated.")
            st.rerun()

        st.markdown("### Your activity")
        st.write(f"**Posts:** {len([p for p in get_posts() if p.get('uid') == uid])}")
        st.write(f"**Followers:** {len(profile.get('followers', []))}")
        st.write(f"**Following:** {len(profile.get('following', []))}")

        st.markdown("### Your posts")
        for post in get_posts():
            if post.get("uid") == uid:
                show_post(post, user)


# -------------------------------------------------
# APP ROUTER
# -------------------------------------------------
if not st.session_state.get("pg_user"):
    auth_screen()
else:
    if db:
        main_app()
    else:
        st.error("Firebase setup required.")
