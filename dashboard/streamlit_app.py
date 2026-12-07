import os

import requests
import streamlit as st

API_URL = os.getenv("API_URL", "http://localhost:8000").rstrip("/")
REQUEST_TIMEOUT = 30
INGEST_TIMEOUT = 600

st.set_page_config(
    page_title="RBI + SEBI Regulatory Assistant",
    page_icon="🏦",
    layout="wide",
)
st.title("RBI + SEBI Regulatory Assistant")
st.caption(
    "Research support only. Verify regulatory interpretations against official sources."
)


def _error_detail(response: requests.Response) -> str:
    try:
        payload = response.json()
    except requests.exceptions.JSONDecodeError:
        return response.text[:500] or response.reason
    detail = payload.get("detail")
    return str(detail) if detail else response.reason


def _document_label(document: dict) -> str:
    return (
        f"{document['authority']} · {document['title']} "
        f"· {document['status']} · {document['id']}"
    )


try:
    response = requests.get(f"{API_URL}/documents", timeout=REQUEST_TIMEOUT)
    response.raise_for_status()
    documents = response.json()
except (requests.RequestException, ValueError) as exc:
    documents = []
    st.error(f"Could not load regulatory documents from {API_URL}: {exc}")

with st.sidebar:
    st.subheader("Regulatory library")

    if st.button("Poll official RSS feeds", type="primary"):
        try:
            response = requests.post(
                f"{API_URL}/ingest/poll",
                timeout=INGEST_TIMEOUT,
            )
            if not response.ok:
                raise requests.HTTPError(
                    f"{response.status_code}: {_error_detail(response)}",
                    response=response,
                )
            result = response.json()
            st.success(
                f"Discovered {result['discovered']}; processed {result['processed']}."
            )
            for failure in result.get("failures", []):
                st.error(
                    f"Document {failure['document_id']} failed: {failure['error']}"
                )
            st.rerun()
        except (requests.RequestException, ValueError, KeyError) as exc:
            st.error(f"RSS ingestion failed: {exc}")

    authority_filter = st.selectbox("Authority", ["All", "RBI", "SEBI"])
    status_filter = st.selectbox(
        "Lifecycle status",
        ["All", "unknown", "active", "amended", "repealed", "superseded"],
    )

    filtered_documents = [
        document
        for document in documents
        if (authority_filter == "All" or document["authority"] == authority_filter)
        and (status_filter == "All" or document["status"] == status_filter)
    ]
    st.metric("Documents", len(filtered_documents))

    if documents and all(document["status"] == "unknown" for document in documents):
        st.warning(
            "All indexed documents are unverified. Default question search excludes them; "
            "do not treat RSS discovery as confirmation of legal status."
        )

    st.dataframe(
        [
            {
                "Authority": document["authority"],
                "Title": document["title"],
                "Published": document.get("published_at"),
                "Status": document["status"],
                "Processing": document["processing_status"],
            }
            for document in filtered_documents
        ],
        width="stretch",
        hide_index=True,
    )

st.subheader("Regulatory question")
question = st.text_area(
    "Ask a question about RBI or SEBI materials",
    placeholder="What are the revised penal-interest rates on CRR and SLR shortfalls?",
)
left, right = st.columns(2)
with left:
    as_of = st.date_input("Applicable on (optional)", value=None)
with right:
    include_non_active = st.checkbox(
        "Include unverified or non-active documents",
        value=False,
        help="Included results are clearly labeled with their recorded lifecycle status.",
    )

if include_non_active:
    st.warning(
        "Results may include documents whose current legal effect has not been verified."
    )

if st.button("Ask", disabled=len(question.strip()) < 3):
    payload = {
        "question": question.strip(),
        "include_non_active": include_non_active,
    }
    if as_of:
        payload["as_of"] = as_of.isoformat()

    try:
        response = requests.post(
            f"{API_URL}/ask",
            json=payload,
            timeout=INGEST_TIMEOUT,
        )
        response.raise_for_status()
        result = response.json()
        st.markdown(result["answer"])
        st.caption(f"Answer mode: {result['answer_mode']}")

        citations = result.get("citations", [])
        st.subheader(f"Citations ({len(citations)})")
        if not citations:
            st.info("No applicable indexed source was found.")
        for citation in citations:
            label = (
                f"{citation['authority']} · {citation['title']} · "
                f"paragraph {citation['paragraph']} · status: {citation['status']}"
            )
            with st.expander(label):
                if citation["status"] != "active":
                    st.warning(
                        "This source's current legal effect has not been verified."
                    )
                st.write(citation["excerpt"])
                if citation["source_url"].startswith("https://"):
                    st.link_button("Open official source", citation["source_url"])
    except requests.RequestException as exc:
        detail = (
            _error_detail(exc.response)
            if isinstance(exc, requests.HTTPError) and exc.response is not None
            else str(exc)
        )
        st.error(f"Could not complete the request: {detail}")

st.subheader("Internal policy impact review")
if not documents:
    st.info("Load documents from the API to analyze potential policy impacts.")
else:
    selected_document = st.selectbox(
        "Select a regulatory document",
        documents,
        format_func=_document_label,
    )
    if selected_document["status"] != "active":
        st.warning(
            "Impact matches are preliminary. The selected document's legal status "
            "is not confirmed."
        )

    if st.button("Analyze potential policy impacts"):
        try:
            response = requests.get(
                f"{API_URL}/documents/{selected_document['id']}/policy-impact",
                timeout=REQUEST_TIMEOUT,
            )
            response.raise_for_status()
            impacts = response.json()
            if not impacts:
                st.info("No strong policy matches were found.")
            else:
                st.warning(
                    "These are possible areas for human review, not confirmed "
                    "non-compliance findings."
                )
                st.dataframe(
                    [
                        {
                            "Policy": item["policy"],
                            "Department": item["department"],
                            "Score": item["score"],
                            "Matched terms": ", ".join(item["matched_terms"]),
                            "Review required": item["review_required"],
                        }
                        for item in impacts
                    ],
                    width="stretch",
                    hide_index=True,
                )
        except requests.RequestException as exc:
            detail = (
                _error_detail(exc.response)
                if isinstance(exc, requests.HTTPError) and exc.response is not None
                else str(exc)
            )
            st.error(f"Policy impact request failed: {detail}")

with st.expander("Reviewer lifecycle status update"):
    st.caption(
        "Use only after checking an authoritative source. This action records a "
        "review decision; it is never inferred from RSS."
    )
    review_status = st.selectbox(
        "Reviewed status",
        ["unknown", "active", "amended", "repealed", "superseded"],
        key="review_status",
    )
    review_note = st.text_input("Reviewer note (required)")
    effective_date = st.date_input(
        "Effective date (optional)",
        value=None,
        key="review_effective_date",
    )
    if st.button(
        "Save reviewer decision",
        disabled=not documents or len(review_note.strip()) < 5,
    ):
        payload = {"status": review_status, "note": review_note.strip()}
        if effective_date:
            payload["effective_date"] = effective_date.isoformat()
        try:
            response = requests.patch(
                f"{API_URL}/documents/{selected_document['id']}/status",
                json=payload,
                timeout=REQUEST_TIMEOUT,
            )
            response.raise_for_status()
            st.success("Reviewer decision recorded.")
            st.rerun()
        except requests.RequestException as exc:
            detail = (
                _error_detail(exc.response)
                if isinstance(exc, requests.HTTPError) and exc.response is not None
                else str(exc)
            )
            st.error(f"Could not save status: {detail}")
