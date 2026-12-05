> ## Documentation Index
> Fetch the complete documentation index at: https://docs.cartesia.ai/llms.txt
> Use this file to discover all available pages before exploring further.

# List Voices



## OpenAPI

````yaml latest.yml GET /voices
openapi: 3.0.1
info:
  title: Cartesia API
  version: 0.0.1
servers:
  - url: https://api.cartesia.ai
    description: Production
security: []
paths:
  /voices:
    get:
      tags:
        - Voices
      summary: List Voices
      operationId: voices_list
      parameters:
        - $ref: '#/components/parameters/CartesiaVersionHeader'
        - name: limit
          in: query
          description: The number of Voices to return per page, ranging between 1 and 100.
          required: false
          schema:
            type: integer
            nullable: true
        - name: starting_after
          in: query
          description: >-
            A cursor to use in pagination. `starting_after` is a Voice ID that
            defines your

            place in the list. For example, if you make a /voices request and
            receive 100

            objects, ending with `voice_abc123`, your subsequent call can
            include

            `starting_after=voice_abc123` to fetch the next page of the list.
          required: false
          schema:
            type: string
            nullable: true
        - name: ending_before
          in: query
          description: >-
            A cursor to use in pagination. `ending_before` is a Voice ID that
            defines your

            place in the list. For example, if you make a /voices request and
            receive 100

            objects, starting with `voice_abc123`, your subsequent call can
            include

            `ending_before=voice_abc123` to fetch the previous page of the list.
          required: false
          schema:
            type: string
            nullable: true
        - name: q
          in: query
          description: Query string to search for voices by name, description, or Voice ID.
          required: false
          schema:
            type: string
            nullable: true
        - name: is_owner
          in: query
          description: Whether to only return voices owned your organization.
          required: false
          schema:
            type: boolean
            nullable: true
        - name: gender
          in: query
          description: The gender presentation of the voices to return.
          required: false
          schema:
            $ref: '#/components/schemas/GenderPresentation'
            nullable: true
        - name: language
          in: query
          description: >-
            Filter voices by a language or language-locale pair such as `en` or
            `en-GB`. A language-locale pair returns accents for that specific
            locale; a language alone returns all accents for that language. Both
            `-` and `_` separators are accepted.
          required: false
          schema:
            type: string
            nullable: true
        - name: expand[]
          in: query
          description: Additional fields to include in the response.
          required: false
          schema:
            type: array
            items:
              $ref: '#/components/schemas/VoiceExpandOptions'
            nullable: true
      responses:
        '200':
          description: ''
          content:
            application/json:
              schema:
                $ref: '#/components/schemas/GetVoicesResponse'
      security:
        - APIKeyAuth: []
components:
  parameters:
    CartesiaVersionHeader:
      name: Cartesia-Version
      in: header
      description: API version header.
      required: true
      schema:
        type: string
        format: date
        example: '2026-08-14'
        default: '2026-08-14'
        enum:
          - '2026-08-14'
  schemas:
    GenderPresentation:
      title: GenderPresentation
      type: string
      enum:
        - masculine
        - feminine
        - gender_neutral
    VoiceExpandOptions:
      title: VoiceExpandOptions
      type: string
      enum:
        - preview_file_url
    GetVoicesResponse:
      title: GetVoicesResponse
      type: object
      properties:
        data:
          type: array
          items:
            $ref: '#/components/schemas/Voice'
          description: The paginated list of voices.
        has_more:
          type: boolean
          description: Whether there are more voices to fetch.
        next_page:
          $ref: '#/components/schemas/VoiceId'
          nullable: true
          description: >-
            An ID that can be passed as `starting_after` or `ending_before` to
            get the next page of voices.
      required:
        - data
        - has_more
    Voice:
      title: Voice
      type: object
      properties:
        id:
          $ref: '#/components/schemas/VoiceId'
        is_owner:
          type: boolean
          description: Whether your organization owns the voice.
        status:
          type: string
          enum:
            - active
            - archived
          description: Status of the voice.
        access:
          type: string
          enum:
            - private
            - public
          description: >-
            Who can use the resource. `private` means only the owner can use the
            resource. `public` means everyone can use the resource.
        name:
          type: string
          description: The display name of the voice. Does not include the tagline.
        tagline:
          type: string
          description: >-
            A short descriptor for the voice (at most 32 characters). Empty
            string when unset.
          default: ''
          maximum: 32
        description:
          type: string
          description: >-
            A description for the voice, typically longer than the tagline if
            both are provided.
        gender:
          $ref: '#/components/schemas/GenderPresentation'
          nullable: true
          description: The gender of the voice, if specified.
        created_at:
          type: string
          format: date-time
          description: The date and time the voice was created.
        preview_file_url:
          type: string
          nullable: true
          description: >-
            A URL to download a preview audio file for this voice. Useful to
            avoid consuming credits when looking for the right voice. The URL
            requires the same Authorization header. Voice previews may be
            changed, moved, or deleted so you should avoid storing the URL
            permanently. This property will be null if there's no preview
            available. Only included when `expand[]` includes
            `preview_file_url`.
        language:
          $ref: '#/components/schemas/VoiceLanguage'
          deprecated: true
          description: >-
            Deprecated. Prefer `accents[].locale` (BCP-47). ISO 639-1 language
            code (e.g. `en`, `fr`, `zh`).
        accents:
          type: array
          description: >-
            Accents the voice sounds native in, with the original accent marked
            `is_native: true`. In any other [supported
            language](/build-with-cartesia/tts-models/latest#language-support),
            the voice speaks with that original accent. Only available for
            voices with known accent information.
          items:
            $ref: '#/components/schemas/VoiceAccentsItem'
          example:
            - accent: general-american
              locale: en-US
              is_native: true
            - accent: mexican
              locale: es-MX
              is_native: false
        country:
          $ref: '#/components/schemas/VoiceCountry'
          nullable: true
          description: >-
            Deprecated. Prefer `accents[].locale` (BCP-47). ISO 3166-1 alpha-2
            country code when available (e.g. `US`, `GB`, `FR`).
          deprecated: true
        is_pro:
          type: boolean
          description: Whether this voice is a pro voice clone.
        visibility:
          type: string
          enum:
            - owner
            - all
          description: >-
            When the resource is returned by the list endpoint. `owner` means
            the resource appears for the owner only. `all` means the resource
            appears for all users.
      required:
        - id
        - is_owner
        - status
        - access
        - visibility
        - name
        - tagline
        - description
        - created_at
        - language
      example:
        id: db6b0ed5-d5d3-463d-ae85-518a07d3c2b4
        is_owner: false
        status: active
        access: public
        name: Skylar
        tagline: Friendly Guide
        description: Approachable American female ideal for customer care and support.
        gender: feminine
        language: en
        accents:
          - accent: general-american
            locale: en-US
            is_native: true
          - accent: hindi
            locale: hi-IN
            is_native: false
          - accent: mexican
            locale: es-MX
            is_native: false
          - accent: high-german
            locale: de-DE
            is_native: false
          - accent: israeli
            locale: he-IL
            is_native: false
          - accent: italian
            locale: it-IT
            is_native: false
          - accent: brazilian-portuguese
            locale: pt-BR
            is_native: false
          - accent: central-tamil
            locale: ta-IN
            is_native: false
        country: US
        created_at: '2026-03-31T17:37:05.961874Z'
        visibility: all
    VoiceId:
      title: VoiceId
      type: string
      description: >-
        The ID of the voice. Find one in the [Voice
        Library](https://play.cartesia.ai/voices) or via [List
        Voices](/api-reference/voices/list).
    VoiceLanguage:
      type: string
      description: The voice's language, as an ISO 639-1 code (e.g. `en`, `fr`, `zh`)
      example: en
    VoiceAccentsItem:
      title: VoiceAccentsItem
      type: object
      description: >-
        One accent this voice sounds native in. `accent` is an accent id from
        [GET /accents](/api-reference/accents/list).
      properties:
        accent:
          allOf:
            - $ref: '#/components/schemas/VoiceAccent'
          description: >-
            Accent id from [GET /accents](/api-reference/accents/list) (e.g.
            `southern-us`).
        locale:
          type: string
          pattern: ^[a-z]{2}-[A-Z]{2}$
          description: The accent's BCP-47 language-region tag (e.g. `en-US`).
        is_native:
          type: boolean
          description: >-
            Whether this is the accent the voice was originally recorded in.
            It's the accent the voice falls back to when it speaks a language it
            has no matching accent for.
      required:
        - accent
        - locale
        - is_native
    VoiceCountry:
      title: VoiceCountry
      type: string
      description: >-
        The country associated with the voice, as an ISO 3166-1 alpha-2 code
        when available (e.g. `US`, `GB`, `FR`).
      example: US
    VoiceAccent:
      title: VoiceAccent
      description: >-
        Accent id from [GET /accents](/api-reference/accents/list) (for example
        `southern-us` or `parisian`). Must be valid for the voice's `language`.
      oneOf:
        - title: Arabic
          description: Only available when language is Arabic (`ar`).
          type: string
          enum:
            - egyptian-arabic
            - emirati-arabic
            - khaleeji
            - middle-eastern-arabic
            - modern-standard-arabic
        - title: Basque
          description: Only available when language is Basque (`eu`).
          type: string
          enum:
            - standard-basque
        - title: Bengali
          description: Only available when language is Bengali (`bn`).
          type: string
          enum:
            - indian-bengali
            - jessore
        - title: Bulgarian
          description: Only available when language is Bulgarian (`bg`).
          type: string
          enum:
            - bulgarian
        - title: Cantonese
          description: Only available when language is Cantonese (`yue`).
          type: string
          enum:
            - hong-kong-cantonese
        - title: Catalan
          description: Only available when language is Catalan (`ca`).
          type: string
          enum:
            - central-catalan
            - valencian
        - title: Chinese
          description: Only available when language is Chinese (`zh`).
          type: string
          enum:
            - mandarin
            - taiwanese-mandarin
        - title: Croatian
          description: Only available when language is Croatian (`hr`).
          type: string
          enum:
            - zagreb
        - title: Czech
          description: Only available when language is Czech (`cs`).
          type: string
          enum:
            - czech
        - title: Danish
          description: Only available when language is Danish (`da`).
          type: string
          enum:
            - danish
        - title: Dutch
          description: Only available when language is Dutch (`nl`).
          type: string
          enum:
            - belgian-dutch
            - randstad
        - title: English
          description: Only available when language is English (`en`).
          type: string
          enum:
            - african-american
            - arabic-english
            - australian
            - british
            - california
            - canadian-english
            - general-american
            - indian-english
            - irish
            - midwestern-american
            - new-york
            - new-zealand
            - philippine-english
            - scottish
            - singaporean
            - south-african
            - southern-us
        - title: Finnish
          description: Only available when language is Finnish (`fi`).
          type: string
          enum:
            - finnish
        - title: French
          description: Only available when language is French (`fr`).
          type: string
          enum:
            - african-french
            - belgian-french
            - canadian-french
            - parisian
        - title: Galician
          description: Only available when language is Galician (`gl`).
          type: string
          enum:
            - standard-galician
        - title: Georgian
          description: Only available when language is Georgian (`ka`).
          type: string
          enum:
            - tbilisi
        - title: German
          description: Only available when language is German (`de`).
          type: string
          enum:
            - austrian-german
            - standard-german
            - swiss-standard
        - title: Greek
          description: Only available when language is Greek (`el`).
          type: string
          enum:
            - thessaloniki
        - title: Gujarati
          description: Only available when language is Gujarati (`gu`).
          type: string
          enum:
            - parsi
        - title: Hebrew
          description: Only available when language is Hebrew (`he`).
          type: string
          enum:
            - israeli
        - title: Hindi
          description: Only available when language is Hindi (`hi`).
          type: string
          enum:
            - bagheli
            - standard-hindi
        - title: Hungarian
          description: Only available when language is Hungarian (`hu`).
          type: string
          enum:
            - budapest
        - title: Indonesian
          description: Only available when language is Indonesian (`id`).
          type: string
          enum:
            - standard-indonesian
        - title: Italian
          description: Only available when language is Italian (`it`).
          type: string
          enum:
            - abruzzo-italian
            - campania
            - standard-italian
        - title: Japanese
          description: Only available when language is Japanese (`ja`).
          type: string
          enum:
            - standard-japanese
        - title: Kannada
          description: Only available when language is Kannada (`kn`).
          type: string
          enum:
            - southern-karnataka
        - title: Korean
          description: Only available when language is Korean (`ko`).
          type: string
          enum:
            - korean
        - title: Malay
          description: Only available when language is Malay (`ms`).
          type: string
          enum:
            - malay
        - title: Malayalam
          description: Only available when language is Malayalam (`ml`).
          type: string
          enum:
            - north-kerala
        - title: Marathi
          description: Only available when language is Marathi (`mr`).
          type: string
          enum:
            - konkani
        - title: Norwegian
          description: Only available when language is Norwegian (`no`).
          type: string
          enum:
            - oslo
        - title: Odia
          description: Only available when language is Odia (`or`).
          type: string
          enum:
            - odia
        - title: Polish
          description: Only available when language is Polish (`pl`).
          type: string
          enum:
            - polish
        - title: Portuguese
          description: Only available when language is Portuguese (`pt`).
          type: string
          enum:
            - brazilian-portuguese
            - european-portuguese
        - title: Punjabi
          description: Only available when language is Punjabi (`pa`).
          type: string
          enum:
            - powadhi
        - title: Romanian
          description: Only available when language is Romanian (`ro`).
          type: string
          enum:
            - moldovan
            - romanian
        - title: Russian
          description: Only available when language is Russian (`ru`).
          type: string
          enum:
            - russian
        - title: Slovak
          description: Only available when language is Slovak (`sk`).
          type: string
          enum:
            - slovak
        - title: Spanish
          description: Only available when language is Spanish (`es`).
          type: string
          enum:
            - argentinian
            - camba
            - castilian
            - chilean
            - colombian
            - dominican
            - mexican
            - panamanian
            - peruvian
            - puerto-rican
            - united-states-spanish
        - title: Swedish
          description: Only available when language is Swedish (`sv`).
          type: string
          enum:
            - stockholm
        - title: Tagalog
          description: Only available when language is Tagalog (`tl`).
          type: string
          enum:
            - manila
        - title: Tamil
          description: Only available when language is Tamil (`ta`).
          type: string
          enum:
            - central-tamil
        - title: Telugu
          description: Only available when language is Telugu (`te`).
          type: string
          enum:
            - telangana
        - title: Thai
          description: Only available when language is Thai (`th`).
          type: string
          enum:
            - central-thai
        - title: Turkish
          description: Only available when language is Turkish (`tr`).
          type: string
          enum:
            - istanbul
        - title: Ukrainian
          description: Only available when language is Ukrainian (`uk`).
          type: string
          enum:
            - kyiv
        - title: Urdu
          description: Only available when language is Urdu (`ur`).
          type: string
          enum:
            - indian-urdu
            - urdu
        - title: Vietnamese
          description: Only available when language is Vietnamese (`vi`).
          type: string
          enum:
            - central-vietnamese
            - southern-vietnamese
        - title: Welsh
          description: Only available when language is Welsh (`cy`).
          type: string
          enum:
            - welsh
  securitySchemes:
    APIKeyAuth:
      type: http
      scheme: bearer
      bearerFormat: API Key
      description: >-
        Cartesia API key (`sk_car_...`). Get one at
        [play.cartesia.ai/keys](https://play.cartesia.ai/keys).
      x-default: $CARTESIA_API_KEY

````