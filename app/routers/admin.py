from pathlib import Path
import secrets
from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import delete, or_, select
from sqlalchemy.orm import Session
from ..auth import require_admin, verify_credentials
from ..config import IMAGE_EXTENSIONS
from ..database import get_db
from ..models import Category, NewsItem, Referee, Submission, SubmissionScore, Winner
from ..services.uploads import save_image_upload

router = APIRouter(prefix="/admin")


def csrf_token(request: Request) -> str:
    token = request.session.get("csrf_token")
    if not token:
        token = secrets.token_urlsafe(32)
        request.session["csrf_token"] = token
    return token


def verify_csrf(request: Request, token: str):
    expected = request.session.get("csrf_token")
    if not expected or not secrets.compare_digest(expected, token):
        raise HTTPException(status_code=403, detail="درخواست نامعتبر است.")


def _format_score(value: float) -> str:
    rounded = round(value, 2)
    if rounded.is_integer():
        return str(int(rounded))
    return f"{rounded:.2f}".rstrip("0").rstrip(".")


@router.get("/login", response_class=HTMLResponse)
def login_page(request: Request):
    if request.session.get("admin_authenticated"):
        return RedirectResponse("/admin", status_code=303)
    return request.app.state.templates.TemplateResponse(
        request=request,
        name="admin_login.html",
        context={"request": request, "error": None, "csrf_token": csrf_token(request)},
    )


@router.post("/login")
def login(request: Request, username: str = Form(...), password: str = Form(...), csrf: str = Form(...)):
    verify_csrf(request, csrf)
    if not verify_credentials(username.strip(), password):
        return request.app.state.templates.TemplateResponse(
            request=request,
            name="admin_login.html",
            context={"request": request, "error": "نام کاربری یا رمز عبور صحیح نیست.", "csrf_token": csrf_token(request)},
            status_code=401,
        )
    request.session.clear()
    request.session["admin_authenticated"] = True
    request.session["admin_username"] = username.strip()
    csrf_token(request)
    return RedirectResponse("/admin", status_code=303)


@router.post("/logout")
def logout(request: Request):
    request.session.clear()
    return RedirectResponse("/admin/login", status_code=303)


@router.get("", response_class=HTMLResponse, dependencies=[Depends(require_admin)])
def dashboard(
    request: Request,
    db: Session = Depends(get_db),
    q: str = "",
    status: str = "all",
    category: str = "all",
    jury_category: str = "all",
    jury_status: str = "approved",
):
    stmt = select(Submission).order_by(Submission.id.desc())
    if q.strip():
        term = f"%{q.strip()}%"
        stmt = stmt.where(
            or_(
                Submission.full_name.ilike(term),
                Submission.phone.ilike(term),
                Submission.title.ilike(term),
                Submission.original_filename.ilike(term),
            )
        )
    if status in {"pending", "approved", "rejected"}:
        stmt = stmt.where(Submission.status == status)
    if category != "all":
        stmt = stmt.where(Submission.category_slug == category)
    submissions = db.scalars(stmt).all()

    categories = db.scalars(select(Category).order_by(Category.id)).all()
    categories_by_slug = {c.slug: c for c in categories}
    winners = db.scalars(select(Winner).order_by(Winner.id.desc())).all()
    # Only approved submissions are offered as winner candidates. A submission can
    # be selected once; its existing uploaded file is reused automatically.
    used_submission_ids = set(
        db.scalars(select(Winner.source_submission_id).where(Winner.source_submission_id.is_not(None))).all()
    )
    winner_candidates = db.scalars(
        select(Submission)
        .where(Submission.status == "approved", ~Submission.id.in_(used_submission_ids) if used_submission_ids else True)
        .order_by(Submission.id.desc())
    ).all()

    # Jury / Referee grading & automatic Top-3 calculation
    referees = db.scalars(select(Referee).order_by(Referee.id)).all()
    active_referees = [r for r in referees if r.active]
    active_referee_ids = {r.id for r in active_referees}
    all_scores = db.scalars(select(SubmissionScore)).all()
    score_lookup: dict[tuple[int, int], float] = {
        (item.submission_id, item.referee_id): float(item.score)
        for item in all_scores
    }

    all_submissions_for_ranking = db.scalars(
        select(Submission).where(Submission.status != "rejected").order_by(Submission.id.desc())
    ).all()

    def build_jury_entry(sub: Submission) -> dict:
        ref_scores = {}
        total = 0.0
        votes = 0
        for ref in active_referees:
            val = score_lookup.get((sub.id, ref.id))
            if val is not None and ref.id in active_referee_ids:
                ref_scores[ref.id] = _format_score(val)
                total += val
                votes += 1
            else:
                ref_scores[ref.id] = ""
        avg = (total / votes) if votes else 0.0
        ext = Path(sub.file_path or "").suffix.lower()
        cat = categories_by_slug.get(sub.category_slug)
        return {
            "submission": sub,
            "category_title": cat.title if cat else sub.category_slug,
            "is_image": ext in (IMAGE_EXTENSIONS | {".gif"}),
            "is_video": ext in {".mp4", ".mov", ".webm"},
            "ref_scores": ref_scores,
            "total_score": round(total, 2),
            "total_score_display": _format_score(total),
            "avg_score": round(avg, 2),
            "avg_score_display": _format_score(avg) if votes else "—",
            "votes_count": votes,
            "already_winner": sub.id in used_submission_ids,
        }

    ranked_pool = [
        build_jury_entry(sub)
        for sub in all_submissions_for_ranking
        if sub.status == "approved" or any((sub.id, ref_id) in score_lookup for ref_id in active_referee_ids)
    ]
    ranked_pool.sort(
        key=lambda item: (-item["total_score"], -item["avg_score"], -item["votes_count"], -item["submission"].id)
    )
    top_three_works = [item for item in ranked_pool if item["votes_count"] > 0][:3]
    top_three_ids = {item["submission"].id: idx + 1 for idx, item in enumerate(top_three_works)}

    jury_rows = []
    for entry in ranked_pool:
        sub = entry["submission"]
        if jury_status == "approved" and sub.status != "approved":
            continue
        if jury_category != "all" and sub.category_slug != jury_category:
            continue
        entry["top_rank"] = top_three_ids.get(sub.id)
        jury_rows.append(entry)

    news_items = db.scalars(
        select(NewsItem).order_by(NewsItem.is_pinned.desc(), NewsItem.id.desc())
    ).all()

    gallery_samples_count = sum(
        1
        for sub in all_submissions_for_ranking
        if sub.status == "approved"
        and sub.show_in_gallery
        and Path(sub.file_path or "").suffix.lower() in (IMAGE_EXTENSIONS | {".gif"})
    )

    stats = {
        "total": db.query(Submission).count(),
        "pending": db.query(Submission).filter(Submission.status == "pending").count(),
        "approved": db.query(Submission).filter(Submission.status == "approved").count(),
        "rejected": db.query(Submission).filter(Submission.status == "rejected").count(),
        "winners": db.query(Winner).count(),
        "news": len(news_items),
        "referees": len(active_referees),
        "gallery_samples": gallery_samples_count,
    }
    context = {
        "request": request,
        "submissions": submissions,
        "categories": categories,
        "categories_by_slug": categories_by_slug,
        "winners": winners,
        "winner_candidates": winner_candidates,
        "referees": referees,
        "active_referees": active_referees,
        "jury_rows": jury_rows,
        "top_three_works": top_three_works,
        "news_items": news_items,
        "stats": stats,
        "q": q,
        "status": status,
        "category": category,
        "jury_category": jury_category,
        "jury_status": jury_status,
        "image_extensions": IMAGE_EXTENSIONS | {".gif"},
        "csrf_token": csrf_token(request),
    }
    return request.app.state.templates.TemplateResponse(request=request, name="admin.html", context=context)


@router.post("/submissions/{submission_id}/status", dependencies=[Depends(require_admin)])
def update_status(request: Request, submission_id: int, status: str = Form(...), csrf: str = Form(...), db: Session = Depends(get_db)):
    verify_csrf(request, csrf)
    if status not in {"pending", "approved", "rejected"}:
        status = "pending"
    submission = db.get(Submission, submission_id)
    if submission:
        submission.status = status
        db.commit()
    return RedirectResponse(url="/admin", status_code=303)


@router.post("/submissions/{submission_id}/toggle-gallery", dependencies=[Depends(require_admin)])
def toggle_submission_gallery(request: Request, submission_id: int, csrf: str = Form(...), db: Session = Depends(get_db)):
    verify_csrf(request, csrf)
    submission = db.get(Submission, submission_id)
    if submission:
        submission.show_in_gallery = not submission.show_in_gallery
        db.commit()
    return RedirectResponse(url="/admin", status_code=303)


@router.post("/referees/create", dependencies=[Depends(require_admin)])
def create_referee(
    request: Request,
    csrf: str = Form(...),
    name: str = Form(...),
    specialty: str = Form(""),
    db: Session = Depends(get_db),
):
    verify_csrf(request, csrf)
    clean_name = name.strip()
    if not clean_name:
        raise HTTPException(status_code=400, detail="نام داور الزامی است.")
    existing = db.scalar(select(Referee).where(Referee.name == clean_name))
    if existing:
        existing.active = True
        if specialty.strip():
            existing.specialty = specialty.strip()
    else:
        db.add(Referee(name=clean_name, specialty=specialty.strip(), active=True))
    db.commit()
    return RedirectResponse("/admin#jury-section", status_code=303)


@router.post("/referees/{referee_id}/toggle", dependencies=[Depends(require_admin)])
def toggle_referee(request: Request, referee_id: int, csrf: str = Form(...), db: Session = Depends(get_db)):
    verify_csrf(request, csrf)
    referee = db.get(Referee, referee_id)
    if referee:
        referee.active = not referee.active
        db.commit()
    return RedirectResponse("/admin#jury-section", status_code=303)


@router.post("/referees/{referee_id}/delete", dependencies=[Depends(require_admin)])
def delete_referee(request: Request, referee_id: int, csrf: str = Form(...), db: Session = Depends(get_db)):
    verify_csrf(request, csrf)
    referee = db.get(Referee, referee_id)
    if referee:
        db.execute(delete(SubmissionScore).where(SubmissionScore.referee_id == referee_id))
        db.delete(referee)
        db.commit()
    return RedirectResponse("/admin#jury-section", status_code=303)


@router.post("/submissions/{submission_id}/scores", dependencies=[Depends(require_admin)])
async def save_submission_scores(request: Request, submission_id: int, db: Session = Depends(get_db)):
    form_data = await request.form()
    verify_csrf(request, str(form_data.get("csrf", "")))
    submission = db.get(Submission, submission_id)
    if not submission:
        raise HTTPException(status_code=404, detail="اثر مورد نظر یافت نشد.")

    active_referees = db.scalars(select(Referee).where(Referee.active.is_(True))).all()
    for referee in active_referees:
        field_name = f"score_{referee.id}"
        if field_name not in form_data:
            continue
        raw_val = str(form_data.get(field_name, "")).strip()
        existing = db.scalar(
            select(SubmissionScore).where(
                SubmissionScore.submission_id == submission_id,
                SubmissionScore.referee_id == referee.id,
            )
        )
        if raw_val == "":
            if existing:
                db.delete(existing)
            continue
        try:
            numeric_val = float(raw_val)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=f"امتیاز واردشده برای {referee.name} نامعتبر است.") from exc
        if numeric_val < 0 or numeric_val > 100:
            raise HTTPException(status_code=400, detail="امتیاز هر داور باید بین ۰ تا ۱۰۰ باشد.")
        rounded_val = round(numeric_val, 2)
        if existing:
            existing.score = rounded_val
        else:
            db.add(SubmissionScore(submission_id=submission_id, referee_id=referee.id, score=rounded_val))

    db.commit()
    return RedirectResponse("/admin#jury-section", status_code=303)


@router.post("/news/create", dependencies=[Depends(require_admin)])
def create_news(
    request: Request,
    csrf: str = Form(...),
    title: str = Form(...),
    badge: str = Form("اطلاعیه"),
    event_date_text: str = Form(""),
    location: str = Form(""),
    summary: str = Form(""),
    content: str = Form(""),
    is_pinned: str | None = Form(None),
    db: Session = Depends(get_db),
):
    verify_csrf(request, csrf)
    if not title.strip():
        raise HTTPException(status_code=400, detail="عنوان خبر الزامی است.")
    news = NewsItem(
        title=title.strip(),
        badge=badge.strip() or "اطلاعیه",
        event_date_text=event_date_text.strip(),
        location=location.strip(),
        summary=summary.strip(),
        content=content.strip() or summary.strip(),
        published=True,
        is_pinned=bool(is_pinned),
    )
    db.add(news)
    db.commit()
    return RedirectResponse("/admin#news-section", status_code=303)


@router.post("/news/{news_id}/edit", dependencies=[Depends(require_admin)])
def edit_news(
    request: Request,
    news_id: int,
    csrf: str = Form(...),
    title: str = Form(...),
    badge: str = Form("اطلاعیه"),
    event_date_text: str = Form(""),
    location: str = Form(""),
    summary: str = Form(""),
    content: str = Form(""),
    is_pinned: str | None = Form(None),
    db: Session = Depends(get_db),
):
    verify_csrf(request, csrf)
    news = db.get(NewsItem, news_id)
    if news:
        news.title = title.strip()
        news.badge = badge.strip() or "اطلاعیه"
        news.event_date_text = event_date_text.strip()
        news.location = location.strip()
        news.summary = summary.strip()
        news.content = content.strip()
        news.is_pinned = bool(is_pinned)
        db.commit()
    return RedirectResponse("/admin#news-section", status_code=303)


@router.post("/news/{news_id}/toggle", dependencies=[Depends(require_admin)])
def toggle_news(request: Request, news_id: int, csrf: str = Form(...), db: Session = Depends(get_db)):
    verify_csrf(request, csrf)
    news = db.get(NewsItem, news_id)
    if news:
        news.published = not news.published
        db.commit()
    return RedirectResponse("/admin#news-section", status_code=303)


@router.post("/news/{news_id}/delete", dependencies=[Depends(require_admin)])
def delete_news(request: Request, news_id: int, csrf: str = Form(...), db: Session = Depends(get_db)):
    verify_csrf(request, csrf)
    news = db.get(NewsItem, news_id)
    if news:
        db.delete(news)
        db.commit()
    return RedirectResponse("/admin#news-section", status_code=303)


@router.post("/winners/create", dependencies=[Depends(require_admin)])
def create_winner(
    request: Request,
    csrf: str = Form(...),
    submission_id: int = Form(...),
    rank_title: str = Form(...),
    description: str = Form(""),
    db: Session = Depends(get_db),
):
    verify_csrf(request, csrf)
    submission = db.get(Submission, submission_id)
    if not submission or submission.status != "approved":
        raise HTTPException(status_code=400, detail="اثر انتخاب‌شده باید تأیید شده باشد.")

    existing = db.scalar(select(Winner).where(Winner.source_submission_id == submission.id))
    if existing:
        raise HTTPException(status_code=409, detail="این اثر قبلاً به عنوان برگزیده ثبت شده است.")

    winner = Winner(
        source_submission_id=submission.id,
        full_name=submission.full_name.strip(),
        category_slug=submission.category_slug,
        rank_title=rank_title.strip(),
        work_title=submission.title.strip(),
        description=(description.strip() or (submission.description or "").strip()),
        # Reuse the exact file already uploaded by the participant. No second upload.
        image_path=submission.file_path,
        published=True,
    )
    db.add(winner)
    db.commit()
    return RedirectResponse("/admin", status_code=303)


@router.post("/winners/{winner_id}/edit", dependencies=[Depends(require_admin)])
async def edit_winner(
    request: Request,
    winner_id: int,
    csrf: str = Form(...),
    full_name: str = Form(...),
    category_slug: str = Form(...),
    rank_title: str = Form(...),
    work_title: str = Form(...),
    description: str = Form(""),
    image: UploadFile | None = File(None),
    db: Session = Depends(get_db),
):
    verify_csrf(request, csrf)
    winner = db.get(Winner, winner_id)
    if winner:
        winner.full_name = full_name.strip()
        winner.category_slug = category_slug
        winner.rank_title = rank_title.strip()
        winner.work_title = work_title.strip()
        winner.description = description.strip()
        if image and image.filename:
            winner.image_path, _ = await save_image_upload(image)
        db.commit()
    return RedirectResponse("/admin", status_code=303)


@router.post("/winners/{winner_id}/toggle", dependencies=[Depends(require_admin)])
def toggle_winner(request: Request, winner_id: int, csrf: str = Form(...), db: Session = Depends(get_db)):
    verify_csrf(request, csrf)
    winner = db.get(Winner, winner_id)
    if winner:
        winner.published = not winner.published
        db.commit()
    return RedirectResponse("/admin", status_code=303)


@router.post("/winners/{winner_id}/delete", dependencies=[Depends(require_admin)])
def delete_winner(request: Request, winner_id: int, csrf: str = Form(...), db: Session = Depends(get_db)):
    verify_csrf(request, csrf)
    winner = db.get(Winner, winner_id)
    if winner:
        db.delete(winner)
        db.commit()
    return RedirectResponse("/admin", status_code=303)
