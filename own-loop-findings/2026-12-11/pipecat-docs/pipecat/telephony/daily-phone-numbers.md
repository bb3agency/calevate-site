---
agent:
  instructions: Use this search API to find relevant content across this site with keywords or natural-language queries, instead of crawling individual pages. Results are returned in Markdown.
  endpoint: https://docs.pipecat.ai/.well-known/search?q={query}
  method: GET
  documentation: https://developers.cloudflare.com/ai-search/how-to/search-for-agents/
---

> ## Documentation Index
> Fetch the complete documentation index at: https://docs.pipecat.ai/llms.txt
> Use this file to discover all available pages before exploring further.

# Daily Phone Numbers

> Purchase and manage phone numbers for Daily's PSTN services to give your Pipecat bots dial-in and dial-out.

Use Daily's [REST API](https://docs.daily.co/reference/rest-api/phone-numbers) to find, buy, list, and release phone numbers programmatically.

> [!TIP]
>
> You can also purchase phone numbers through the Pipecat Cloud Dashboard by
> going to `Settings` > `Telephony` and following the UI.

### Search for available phone numbers

We offer several [search filters](https://docs.daily.co/reference/rest-api/phone-numbers/list-available-numbers), such as, `region`, `city`, `areacode`, etc that can help narrow down the search space for a phone number. The response contains phone numbers that meet the chosen criteria. For simplicity, in the below examples, we will use `+19499870006` as an example `phone_number`.

```bash Request theme={null}
curl --request GET \
  --url 'https://api.daily.co/v1/list-available-numbers?region=CA' \
  --header 'Authorization: Bearer $DAILY_API_KEY'
```

```js Success theme={null}
{
    "total_count": 1,
    "data": [{
        "number": "+19499800001",
        "region": "CA"
    }]
}
```

### Buy a phone number

To purchase the chosen number, make a POST request to the [buy-phone-number](https://docs.daily.co/reference/rest-api/phone-numbers/buy-phone-number) and pass the chosen phone number in the data field. The response returns the phone number and a unique id. The unique id is needed when releasing the chosen phone number, for example.

```bash Request theme={null}
curl --request POST \
  --url 'https://api.daily.co/v1/buy-phone-number' \
  --header 'Authorization: Bearer $DAILY_API_KEY' \
  --header 'Content-Type: application/json' \
  --data '{
        "number": "+19499800001"
}'
```

```js Success theme={null}
{
    "id": "5ccc01ca-f448-4f17-b7b4-cf354b7b8256",
    "number": "+19499800001"
}
```

> [!NOTE]
>
> Use the id to select the desired phone number for dial-out. Pass it as
> `callerId` in the `start_dialout` API or include it in the `dialout_settings`
> JSON.

### Release a phone number

To release a phone number associated with your account. Successfully deleting the number takes the phone number out of operation.

> [!WARNING]
>
> For compliance reasons, a phone number cannot be released until 14 days after
> purchase. A successful release operation cannot be undone, and the phone
> number will be taken out of operation.

```bash Request theme={null}
curl -H "Content-Type: application/json" \
  -H "Authorization: Bearer $DAILY_API_KEY" \
  -XDELETE \
  https://api.daily.co/v1/release-phone-number/5ccc01ca-f448-4f17-b7b4-cf354b7b8256
```

```js Success theme={null}
{
  "deleted": true,
  "id": "0cb313e1-211f-4be0-833d-8c7305b19902",
}
```

```js Failure theme={null}
{
  ("Failed to release new number, try again in 14 days");
}
```

### List all purchased phone numbers

You can also list all your purchased phone numbers using the following [API](https://docs.daily.co/reference/rest-api/phone-numbers/purchased-phone-numbers)

```bash Request theme={null}
curl --request GET \
  --url 'https://api.daily.co/v1/purchased-phone-numbers' \
  --header 'Authorization: Bearer $DAILY_API_KEY'
```

```js Success theme={null}
{
    "total_count": 1,
    "data": [{
        "name": null,
        "id": "5ccc01ca-f448-4f17-b7b4-cf354b7b8256",
        "created_date": "Mon, 19 Aug 2024 18:50:34 +0000",
        "type": "purchased_phone_number",
        "number": "+19499800001",
        "status": "verified",
        "verified": true
    }]
}
```

### CNAM Registration

Please contact `help@daily.co` for adding Caller Name (CNAM) to the purchased phone numbers. Daily will need your Name or Company Name to register with the United States CNAM Registry. Once registered, the Caller ID will display the appropriate name on the calling party's device.

We need the following information:

* All phone numbers and the corresponding CNAM entry. A CNAM entry can only be 14 letter long, including spaces.
* Company documents
* An employee's ID/driver's license

> [!NOTE]
>
> It can take up to 48 hours for the CNAM to reflect on the national caller ID
> name database and can take longer to update for major carriers, who check the
> national database periodically.


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.