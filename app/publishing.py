"""Official social publishing adapters for authorized accounts only.

All credentials are read from the local environment. Never log or return tokens.
"""
from __future__ import annotations
import os, time, mimetypes
from pathlib import Path
from urllib.parse import urlparse
import httpx

class PublishingError(RuntimeError):
    pass

def provider_status():
    return {
        "tiktok": bool(os.getenv("TIKTOK_ACCESS_TOKEN")),
        "instagram": bool(os.getenv("INSTAGRAM_ACCESS_TOKEN") and os.getenv("INSTAGRAM_USER_ID")),
        "youtube": bool(os.getenv("YOUTUBE_ACCESS_TOKEN") or (os.getenv("YOUTUBE_REFRESH_TOKEN") and os.getenv("YOUTUBE_CLIENT_ID") and os.getenv("YOUTUBE_CLIENT_SECRET"))),
        "instagram_media_host": bool(os.getenv("INSTAGRAM_PUBLIC_MEDIA_BASE_URL")),
    }

def _require_video(path: Path):
    if not path.is_file() or path.suffix.lower() != ".mp4":
        raise PublishingError("A rendered MP4 video is required.")
    return path.stat().st_size


def tiktok_creator_info():
    token=os.getenv("TIKTOK_ACCESS_TOKEN","").strip()
    if not token:
        raise PublishingError("TikTok is not connected.")
    with httpx.Client(timeout=30) as client:
        response=client.post("https://open.tiktokapis.com/v2/post/publish/creator_info/query/",
                             headers={"Authorization":f"Bearer {token}","Content-Type":"application/json; charset=UTF-8"},json={})
        response.raise_for_status()
        payload=response.json()
        if payload.get("error",{}).get("code")!="ok":
            raise PublishingError("TikTok creator info request failed: "+str(payload.get("error",{}).get("message","unknown error")))
        return payload.get("data",{})

def _tiktok(path: Path, caption: str, privacy: str):
    token=os.getenv("TIKTOK_ACCESS_TOKEN","").strip()
    if not token:
        raise PublishingError("TikTok is not connected. Add TIKTOK_ACCESS_TOKEN to your local .env after authorizing your app.")
    headers={"Authorization":f"Bearer {token}","Content-Type":"application/json; charset=UTF-8"}
    with httpx.Client(timeout=60) as client:
        info=client.post("https://open.tiktokapis.com/v2/post/publish/creator_info/query/",headers=headers,json={})
        info.raise_for_status(); info_data=info.json()
        if info_data.get("error",{}).get("code") not in ("ok",None):
            raise PublishingError("TikTok creator information request failed: "+str(info_data["error"].get("message","unknown error")))
        allowed=info_data.get("data",{}).get("privacy_level_options",[])
        if privacy not in allowed:
            raise PublishingError("Selected TikTok privacy is not allowed for this account. Available choices: "+", ".join(allowed))
        size=path.stat().st_size
        chunk=10*1024*1024
        count=(size+chunk-1)//chunk
        init=client.post("https://open.tiktokapis.com/v2/post/publish/video/init/",headers=headers,json={
            "post_info":{"title":caption[:2200],"privacy_level":privacy,"disable_comment":False,"disable_duet":False,"disable_stitch":False},
            "source_info":{"source":"FILE_UPLOAD","video_size":size,"chunk_size":chunk,"total_chunk_count":count}
        })
        init.raise_for_status(); payload=init.json()
        if payload.get("error",{}).get("code")!="ok":
            raise PublishingError("TikTok rejected the post: "+str(payload.get("error",{}).get("message","unknown error")))
        data=payload.get("data",{}); upload_url=data.get("upload_url"); publish_id=data.get("publish_id")
        if not upload_url or not publish_id: raise PublishingError("TikTok did not return upload details.")
        with path.open("rb") as f:
            start=0
            while start<size:
                part=f.read(chunk); end=start+len(part)-1
                up=client.put(upload_url,content=part,headers={"Content-Type":"video/mp4","Content-Length":str(len(part)),"Content-Range":f"bytes {start}-{end}/{size}"})
                if up.status_code not in (200,201,206):
                    raise PublishingError(f"TikTok media upload failed (HTTP {up.status_code}).")
                start=end+1
        return {"post_id":publish_id,"status":"submitted","message":"TikTok accepted the upload request; processing status may take time."}

def _instagram(path: Path, caption: str, public_video_url: str):
    token=os.getenv("INSTAGRAM_ACCESS_TOKEN","").strip()
    user=os.getenv("INSTAGRAM_USER_ID","").strip()
    if not token or not user: raise PublishingError("Instagram is not connected. Configure INSTAGRAM_ACCESS_TOKEN and INSTAGRAM_USER_ID.")
    if not public_video_url or urlparse(public_video_url).scheme!="https":
        raise PublishingError("Instagram Reels requires a publicly reachable HTTPS video URL. Configure media hosting and provide the URL.")
    version=os.getenv("INSTAGRAM_GRAPH_VERSION","v24.0")
    base=f"https://graph.instagram.com/{version}"
    with httpx.Client(timeout=90) as client:
        created=client.post(f"{base}/{user}/media",data={"media_type":"REELS","video_url":public_video_url,"caption":caption[:2200],"share_to_feed":"true","access_token":token})
        created.raise_for_status(); data=created.json()
        container=data.get("id")
        if not container: raise PublishingError("Instagram did not return a media container.")
        ready=False
        for _ in range(30):
            status=client.get(f"{base}/{container}",params={"fields":"status_code","access_token":token})
            status.raise_for_status(); code=status.json().get("status_code")
            if code=="FINISHED": ready=True; break
            if code=="ERROR": raise PublishingError("Instagram could not process the Reel.")
            time.sleep(2)
        if not ready: raise PublishingError("Instagram Reel is still processing. Retry after the media is ready.")
        published=client.post(f"{base}/{user}/media_publish",data={"creation_id":container,"access_token":token})
        published.raise_for_status(); result=published.json()
        if not result.get("id"): raise PublishingError("Instagram did not confirm publication.")
        return {"post_id":result["id"],"status":"published","message":"Instagram Reel published."}

def _youtube_access_token(client: httpx.Client):
    access=os.getenv("YOUTUBE_ACCESS_TOKEN","").strip()
    refresh=os.getenv("YOUTUBE_REFRESH_TOKEN","").strip()
    cid=os.getenv("YOUTUBE_CLIENT_ID","").strip()
    secret=os.getenv("YOUTUBE_CLIENT_SECRET","").strip()
    if refresh and cid and secret:
        response=client.post("https://oauth2.googleapis.com/token",data={"client_id":cid,"client_secret":secret,"refresh_token":refresh,"grant_type":"refresh_token"})
        response.raise_for_status(); access=response.json().get("access_token","")
    if not access: raise PublishingError("YouTube is not connected. Configure OAuth access/refresh credentials in your local .env.")
    return access

def _youtube(path: Path, caption: str, privacy: str):
    with httpx.Client(timeout=180) as client:
        token=_youtube_access_token(client)
        title=(caption.splitlines()[0] if caption.strip() else path.stem)[:100]
        youtube_privacy = {"SELF_ONLY":"private","PUBLIC_TO_EVERYONE":"public","MUTUAL_FOLLOW_FRIENDS":"unlisted","FOLLOWER_OF_CREATOR":"unlisted"}.get(privacy, privacy)
        if youtube_privacy not in {"private","unlisted","public"}: youtube_privacy = "private"
        metadata={"snippet":{"title":title,"description":caption[:5000],"categoryId":"22"},"status":{"privacyStatus":youtube_privacy,"selfDeclaredMadeForKids":False}}
        size=path.stat().st_size
        start=client.post("https://www.googleapis.com/upload/youtube/v3/videos?uploadType=resumable&part=snippet,status",headers={"Authorization":f"Bearer {token}","Content-Type":"application/json; charset=UTF-8","X-Upload-Content-Length":str(size),"X-Upload-Content-Type":"video/mp4"},json=metadata)
        start.raise_for_status(); location=start.headers.get("Location")
        if not location: raise PublishingError("YouTube did not return a resumable upload URL.")
        with path.open("rb") as f:
            uploaded=client.put(location,content=f,headers={"Authorization":f"Bearer {token}","Content-Type":"video/mp4","Content-Length":str(size)})
        uploaded.raise_for_status(); result=uploaded.json()
        if not result.get("id"): raise PublishingError("YouTube did not confirm the upload.")
        return {"post_id":result["id"],"status":"published","message":"YouTube accepted the video upload; processing may continue."}

def publish(platform: str, video_path: str, caption: str, privacy: str="private", public_video_url: str=""):
    path=Path(video_path); _require_video(path)
    if platform=="tiktok": return _tiktok(path,caption,privacy)
    if platform=="instagram": return _instagram(path,caption,public_video_url)
    if platform=="youtube": return _youtube(path,caption,privacy)
    raise PublishingError("Unsupported platform.")
