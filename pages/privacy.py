import streamlit as st

st.set_page_config(page_title="Privacy - Video Finder")
st.title("Privacy")
st.markdown("""
**What is saved.** Your clue, your answers and the videos you were shown are saved when a game ends, to
improve the results. There are no accounts, and your name and email aren't asked for. Please don't type
private details into the clue.

**Who gets it.** Your clue and answers go to the AI service that writes the search phrases (Google Gemini,
Groq or Claude, depending on the setup). The search phrases go to YouTube.

**YouTube.** This app uses YouTube API Services. By using it you agree to the
[YouTube Terms of Service](https://www.youtube.com/t/terms). Google explains how it uses data in the
[Google Privacy Policy](https://policies.google.com/privacy). Video and channel details are deleted from
this app after 30 days. The app never signs in to your YouTube account.

**Cookies.** This app sets no advertising cookies. Playing a video loads YouTube's player, which can set
its own.

**Questions, or to have something deleted.** Open an issue on
[GitHub](https://github.com/Pranav19joshi/YouFinder/issues).
""")
st.page_link("app.py", label="Back to Video Finder")
