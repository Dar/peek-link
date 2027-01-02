const SUMMARY_ENDPOINT = "http://localhost:5000/api/summary";

chrome.runtime.onMessage.addListener((message, _sender, sendResponse) => {
  if (message.action === "GET_SUMMARY") {
    fetchSummary(message)
      .then((data) => sendResponse({ success: true, data }))
      .catch((error) => sendResponse({ success: false, error: error.message }));

    return true;
  }
});

async function fetchSummary({ url, context }) {
  const response = await fetch(SUMMARY_ENDPOINT, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
    },
    body: JSON.stringify({ url, context }),
  });

  if (!response.ok) {
    const body = await response.json().catch(() => null);
    throw new Error(
      body?.error || `Summary request failed with status ${response.status}`,
    );
  }

  return response.json();
}
