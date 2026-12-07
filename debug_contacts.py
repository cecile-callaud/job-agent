"""Dev only: show what the Google search step returns for one cached offer."""
import asyncio, json, litellm
from contacts import MODEL


async def main():
    job = json.load(open("offers_cache.json"))[0]
    query = (f"Search Google for LinkedIn profiles (linkedin.com/in) of people at {job['company']} who could be "
             f"the hiring manager or the recruiter for the job \"{job['title']}\" in {job['location']}. "
             f"List up to 5 people with full name, current job title and the exact linkedin.com/in URL.")
    response = await litellm.acompletion(model=MODEL, messages=[{"role": "user", "content": query}],
                                         tools=[{"googleSearch": {}}], vertex_location="global")
    print("JOB:", job["title"], "|", job["company"])
    print("\n=== TEXT ===\n", response.choices[0].message.content)
    meta = response._hidden_params.get("vertex_ai_grounding_metadata")
    print("\n=== GROUNDING METADATA ===\n", json.dumps(meta, indent=1)[:3000] if meta else None)

asyncio.run(main())
