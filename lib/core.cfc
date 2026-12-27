<cfcomponent displayname="core" hint="Core Library" >

	<cffunction name="init" access="public" returntype="core" output="false" hint="Lib Constructor">
		<cfreturn this />
	</cffunction>


    <cffunction name="refuse" access="public" returntype="struct" output="false"
        hint="Return from a JSON endpoint for an expected business conflict. Only pass a message safe for the caller.">
        <cfargument name="message" type="string" required="true" />
        <cfheader statuscode="409" />
        <cfheader name="X-Refusal" value="true" />
        <cfreturn { "error": arguments.message } />
    </cffunction>

    <!---
    Generate a cryptographically secure URL-safe token.
    Uses AES-256 key generation (32 bytes) encoded as base64url.
    Returns a 43-character URL-safe string.
    --->
    <cffunction name="generateSecureToken" access="public" returntype="string" output="false">
        <cfargument name="bytes" type="numeric" default="32" hint="Number of random bytes (default 32 = 256 bits)" />

        <!--- Generate cryptographically secure random bytes using AES key generation --->
        <cfset var secretKey = generateSecretKey("AES", arguments.bytes * 8) />

        <!--- Decode the base64 key to binary --->
        <cfset var binaryKey = binaryDecode(secretKey, "base64") />

        <!--- Encode as URL-safe base64 (no padding, - instead of +, _ instead of /) --->
        <cfset var base64Token = binaryEncode(binaryKey, "base64") />
        <cfset var urlSafeToken = replace(replace(replace(base64Token, "+", "-", "all"), "/", "_", "all"), "=", "", "all") />

        <cfreturn urlSafeToken />
    </cffunction>




    <cffunction name="ArrayOfStructSort" returntype="array" access="public" output="no">
        <cfargument name="base" type="array" required="yes" />
        <cfargument name="sortType" type="string" required="no" default="text" />
        <cfargument name="sortOrder" type="string" required="no" default="ASC" />
        <cfargument name="pathToSubElement" type="string" required="no" default="" />

        <cfset var tmpStruct = StructNew()>
        <cfset var returnVal = ArrayNew(1)>
        <cfset var i = 0>
        <cfset var keys = "">

        <cfloop from="1" to="#ArrayLen(base)#" index="i">
          <cfset tmpStruct[i] = base[i]>
        </cfloop>

        <cfset keys = StructSort(tmpStruct, sortType, sortOrder, pathToSubElement)>

        <cfloop from="1" to="#ArrayLen(keys)#" index="i">
          <cfset returnVal[i] = tmpStruct[keys[i]]>
        </cfloop>

        <cfreturn returnVal>
    </cffunction>


    <cffunction name="getDateOnly" output="false">
        <cfargument name="date" default="#now()#">

        <cfif isDate(arguments.date)>
            <cfreturn createDate( year(arguments.date), month(arguments.date), day(arguments.date) ) />
        <cfelse>
            <cfreturn "">
        </cfif>
    </cffunction>


    <cffunction name="convertUTCToLocal">
        <cfargument name="utcDateTimeString" default="#now()#" />
        <cfargument name="timezone" default="Australia/Sydney" />

        <cfset utcDateTimeStringToFormat = arguments.utcDateTimeString />

        <cfif isDate(utcDateTimeStringToFormat)>
            <cfset utcDateTimeStringToFormat = dateTimeFormat(utcDateTimeStringToFormat, "yyyy-mm-dd HH:nn") />
        </cfif>

        <!--- Create a SimpleDateFormat object with the expected format --->
        <cfset formatter = createObject("java", "java.text.SimpleDateFormat").init("yyyy-MM-dd HH:mm")>

        <!--- Explicitly set the formatter's timezone to UTC --->
        <cfset formatter.setTimeZone(createObject("java", "java.util.TimeZone").getTimeZone("UTC"))>

        <!--- Parse the string into a Java Date object --->
        <cfset utcDateTime = formatter.parse(utcDateTimeStringToFormat)>

        <!--- Now convert this UTC date to Sydney time --->
        <cfset localTimeZone = createObject("java", "java.util.TimeZone").getTimeZone(arguments.timezone)>
        <cfset formatter.setTimeZone(localTimeZone)>

        <!--- Format the date as string in Sydney timezone --->
        <cfset localDateTimeString = formatter.format(utcDateTime)>

        <cfreturn parseDateTime(localDateTimeString) />

    </cffunction>


    <cffunction name="convertLocalToUTC">
        <cfargument name="localDateTimeString" type="string" required="yes" />
        <cfargument name="timezone" default="Australia/Sydney" type="string" />

        <cfset localDateTimeStringToFormat = arguments.localDateTimeString />

        <cfif isDate(localDateTimeStringToFormat)>
            <cfset localDateTimeStringToFormat = dateTimeFormat(localDateTimeStringToFormat, "yyyy-mm-dd HH:nn") />
        </cfif>

        <!--- Create a SimpleDateFormat object with the expected format --->
        <cfset var formatter = createObject("java", "java.text.SimpleDateFormat").init("yyyy-MM-dd HH:mm")>

        <!--- Set the formatter's timezone to the provided local timezone --->
        <cfset var localTimeZone = createObject("java", "java.util.TimeZone").getTimeZone(arguments.timezone)>
        <cfset formatter.setTimeZone(localTimeZone)>

        <!--- Parse the local date-time string into a Java Date object --->
        <cfset var localDate = formatter.parse(localDateTimeStringToFormat)>

        <!--- Change formatter's timezone to UTC for conversion --->
        <cfset formatter.setTimeZone(createObject("java", "java.util.TimeZone").getTimeZone("UTC"))>

        <!--- Format the date as string in UTC timezone --->
        <cfset var utcDateTimeString = formatter.format(localDate)>

        <cfreturn parseDateTime(utcDateTimeString) />
    </cffunction>


    <cffunction name="generateVerificationCode" access="public" output="false" returntype="string">
        <cfargument name="length" type="numeric" required="false" default="6" />

        <cfset var code = "" />
        <cfset var i = 0 />

        <cfloop from="1" to="#arguments.length#" index="i">
            <cfset code &= randRange(0, 9) />
        </cfloop>

        <cfreturn code />
    </cffunction>


    <cffunction name="hashCode" access="public" output="false" returntype="string">
        <cfargument name="code" type="string" required="true" />
        <cfargument name="salt" type="string" required="true" />

        <cfreturn lCase(hash("#arguments.salt#:#trim(arguments.code)#", "SHA-256")) />
    </cffunction>


    <cffunction name="normalizeRedirectRoute" access="public" output="false" returntype="string">
        <cfargument name="route" type="string" required="true" />
        <cfargument name="fallback" type="string" required="false" default="" />

        <cfset var normalizedRoute = trim(arguments.route ?: "") />

        <cfif !len(normalizedRoute)>
            <cfreturn arguments.fallback />
        </cfif>

        <cfif left(normalizedRoute, 1) NEQ "/" OR left(normalizedRoute, 2) EQ "//">
            <cfreturn arguments.fallback />
        </cfif>

        <cfreturn normalizedRoute />
    </cffunction>


    <cffunction name="getRedirectUrl" access="public" output="false" returntype="string">
        <cfargument name="clear" type="boolean" required="false" default="false" />
        <cfargument name="fallback" type="string" required="false" default="/" />

        <cfset var redirectUrl = arguments.fallback />

        <cfif structKeyExists(session, "login_redirect_route")>
            <cfset redirectUrl = normalizeRedirectRoute(session.login_redirect_route ?: "", arguments.fallback) />
            <cfif arguments.clear>
                <cfset structDelete(session, "login_redirect_route") />
            </cfif>
        </cfif>

        <cfreturn redirectUrl />
    </cffunction>


    <cffunction name="isSuccessfulStatusCode" access="public" output="false" returntype="boolean">
        <cfargument name="statusCode" type="string" required="true" />

        <cfset var parsedCode = val(listFirst(trim(arguments.statusCode ?: ""), " ")) />

        <cfreturn parsedCode GTE 200 AND parsedCode LT 300 />
    </cffunction>


    <cffunction name="hasMoopaProfileTable" access="public" output="false" returntype="boolean">
        <cftry>
            <cfquery name="local.qCheck">
                SELECT 1 FROM moo_profile LIMIT 1
            </cfquery>
            <cfreturn true />
            <cfcatch type="database">
                <cfreturn false />
            </cfcatch>
        </cftry>
    </cffunction>


    <cffunction name="hasSystemProfile" access="public" output="false" returntype="boolean">
        <cfargument name="app_name" type="string" required="false" default="hub" />

        <cfif NOT hasMoopaProfileTable()>
            <cfreturn false />
        </cfif>

        <cfquery name="local.qProfiles">
            SELECT count(*) AS profile_count
            FROM moo_profile
            WHERE app_name = <cfqueryparam cfsqltype="varchar" value="#arguments.app_name#" />
            AND can_login = true
        </cfquery>

        <cfreturn val(local.qProfiles.profile_count) GT 0 />
    </cffunction>




    <cffunction name="logError" returntype="void" output="true">

        <cfargument name="Exception" type="any" required="true" />
        <cfargument name="EventName" type="string" required="false" default="" />


        <cfset error_line = "From: Unknown Line" />
        <cfif arrayLen(arguments.Exception.tagContext?:[])>
            <cfset error_line = "#replaceNoCase(arguments.Exception.tagContext[1].template,"/var/www","")#:#arguments.Exception.tagContext[1].line#" />
        </cfif>


        <cfset var error_data = {
            message = "#arguments.Exception.message#",
            line = "#error_line#",
            tag = "500 Error",
            exception = "#serializeJSON(arguments.Exception)#"
        } />
        <cfset structAppend(error_data, errorLogContext(), true) />

        <cfset new_error_log = application.lib.db.save(
                table_name = "moo_error_log",
                data = error_data,
                returnFormat="cfml"
            ) />

        <!--- Only send email in production when an error recipient is configured. --->
        <cfset local.errorEmailTo = server.system.environment.SYSADMIN_EMAIL ?: "" />
        <cfif (server.system.environment.APP_ENVIRONMENT?:'production') EQ 'production' AND len(trim(local.errorEmailTo))>
            <cfset email_subject = "MOOPA 500 ERROR [#dateFormat(now(),'ddd dd-mmm-yyyy')#]"/>

            <cfsavecontent variable="email_body">
                <cfoutput>
                #error_line# <br>
                #arguments.exception.message?:''# <br>
                <a href="#server.system.environment.base_url#/sysadmin/error_log">Error Log</a>
                </cfoutput>
            </cfsavecontent>

            <cfset result = sendFrameworkEmail(
                to = local.errorEmailTo,
                subject = email_subject,
                html = email_body,
                tag = "500 Error"
            ) />
        </cfif>


    </cffunction>


    <!---
        Framework email (500 errors): Moopa's email library (Cloudflare Email Sending) when it is configured,
        otherwise the project's own Postmark library if it has one. No mail library: nothing is sent.
    --->
    <cffunction name="sendFrameworkEmail" access="public" returntype="struct" output="false">
        <cfargument name="to" type="string" required="true" />
        <cfargument name="subject" type="string" required="true" />
        <cfargument name="html" type="string" required="true" />
        <cfargument name="tag" type="string" default="moopa" />

        <cfif structKeyExists(application.lib, "email") AND application.lib.email.isConfigured()>
            <cfreturn application.lib.email.send(to = arguments.to, subject = arguments.subject, html = arguments.html) />
        </cfif>
        <cfif structKeyExists(application.lib, "postmark")>
            <cfreturn application.lib.postmark.sendEmail(
                to = arguments.to,
                subject = arguments.subject,
                htmlBody = arguments.html,
                tag = arguments.tag
            ) />
        </cfif>
        <cfreturn { success: false, status: 0, skipped: "no mail library configured" } />
    </cffunction>


    <!---
        The request context stored with an error log row: auth, the request data
        (request.data, i.e. the form or JSON body), url and session, as JSON with
        secrets redacted. cgi and the whole request scope are left out.
        Call it on the request thread, before any cfthread.
    --->
    <cffunction name="errorLogContext" access="public" returntype="struct" output="false">
        <cfset var context = {} />
        <cfset var request_data = {} />

        <cftry>
            <cfset request_data = (structKeyExists(request, "data") AND isStruct(request.data)) ? request.data : form />

            <cfset context.current_auth = serializeJSON(redactForLog(session.auth ?: {})) />
            <cfset context.form_scope = serializeJSON(redactForLog(request_data)) />
            <cfset context.url_scope = serializeJSON(redactForLog(url)) />
            <cfset context.session_scope = serializeJSON(redactForLog(session)) />

            <cfcatch>
                <!--- Never let the error log fail on its context --->
            </cfcatch>
        </cftry>

        <cfreturn context />
    </cffunction>


    <!--- Deep copy of a value with secret-looking keys (passwords, tokens, codes, session ids) replaced by "[redacted]" --->
    <cffunction name="redactForLog" access="public" returntype="any" output="false">
        <cfargument name="value" type="any" required="true" />
        <cfargument name="depth" type="numeric" required="false" default="0" />

        <cfset var result = "" />
        <cfset var key = "" />
        <cfset var i = 0 />

        <cfif arguments.depth GT 20>
            <cfreturn "[too deep]" />
        </cfif>

        <cfif isObject(arguments.value)>
            <cfreturn "[component]" />
        </cfif>

        <cfif isStruct(arguments.value)>
            <cfset result = {} />
            <cfloop collection="#arguments.value#" item="key">
                <cfif isSensitiveLogKey(key)>
                    <cfset result[key] = "[redacted]" />
                <cfelseif structKeyExists(arguments.value, key)>
                    <cfset result[key] = redactForLog(arguments.value[key], arguments.depth + 1) />
                </cfif>
            </cfloop>
            <cfreturn result />
        </cfif>

        <cfif isArray(arguments.value)>
            <cfset result = [] />
            <cfloop from="1" to="#arrayLen(arguments.value)#" index="i">
                <cfif arrayIsDefined(arguments.value, i)>
                    <cfset arrayAppend(result, redactForLog(arguments.value[i], arguments.depth + 1)) />
                <cfelse>
                    <cfset arrayAppend(result, "") />
                </cfif>
            </cfloop>
            <cfreturn result />
        </cfif>

        <cfreturn arguments.value />
    </cffunction>


    <cffunction name="isSensitiveLogKey" access="public" returntype="boolean" output="false">
        <cfargument name="key" type="string" required="true" />

        <!--- Exact names (auth codes, PINs, session ids, the deploy/debug url keys), then anything password/secret/token-ish --->
        <cfreturn reFindNoCase("^(code|otp|pin|cfid|sessionid|jsessionid|endpoint_hash_code|deploy|debug)$|password|passwd|secret|token|api_?key|init_?key|authori[sz]ation|cookie|signature|credential|private_?key|(auth|verification|reset|login|access)_code$", arguments.key) GT 0 />
    </cffunction>


    <cffunction name="isInitKey" access="public" returntype="boolean" output="false" hint="Whether candidate is the init key (PROJECT_INIT_KEY), which lets an operator re-initialise the application or bootstrap an empty database outside development. False whenever the key is not configured. The two SHA-256 digests are compared in full, whatever the first difference.">
        <cfargument name="candidate" type="string" required="true" />

        <cfset var key = server.system.environment.PROJECT_INIT_KEY ?: "" />
        <cfset var expected = "" />
        <cfset var actual = "" />
        <cfset var difference = 0 />
        <cfset var i = 0 />

        <cfif NOT len(key) OR NOT len(arguments.candidate)>
            <cfreturn false />
        </cfif>

        <cfset expected = hash(key, "SHA-256") />
        <cfset actual = hash(arguments.candidate, "SHA-256") />

        <cfloop from="1" to="#len(expected)#" index="i">
            <cfset difference = bitOr(difference, bitXor(asc(mid(expected, i, 1)), asc(mid(actual, i, 1)))) />
        </cfloop>

        <cfreturn difference EQ 0 />
    </cffunction>



    <!---
        Sanitizes a filename for safe use as an S3 object key.
        Removes or replaces characters that could cause issues per AWS S3 documentation.
        allowed_extensions: comma list to validate extension (default: standard types). Use "*" for no restriction.
        max_base_length: truncates base name (filename before extension).
    --->
    <cffunction name="sanitize_s3_key" access="public" returntype="string">
        <cfargument name="filename" type="string" required="true" />
        <cfargument name="allowed_extensions" type="string" required="false" default="png,jpg,jpeg,webp,gif,bmp,svg,tiff,tif,pdf,xls,xlsx,xlsm,mp4,webm,mov,avi,mkv,m4v,mp3,wav,ogg,m4a,aac,flac" />
        <cfargument name="max_base_length" type="numeric" required="false" default="0" />

        <cfset var sanitized = arguments.filename />
        <cfset var base_name = "" />
        <cfset var extension = "" />

        <cfif len(arguments.allowed_extensions) AND arguments.allowed_extensions NEQ "*">
            <!--- Strip path segments and parse base + extension --->
            <cfset sanitized = trim(sanitized) />
            <cfset sanitized = reReplace(sanitized, "^.*[\\/]", "", "one") />
            <cfif listLen(sanitized, ".") GT 1>
                <cfset extension = lCase(listLast(sanitized, ".")) />
                <cfset base_name = listDeleteAt(sanitized, listLen(sanitized, "."), ".") />
            <cfelse>
                <cfset base_name = sanitized />
                <cfset extension = "" />
            </cfif>
            <cfif !listFindNoCase(arguments.allowed_extensions, extension)>
                <cfthrow type="InvalidExtension" message="File extension '#extension#' is not allowed. Allowed: #arguments.allowed_extensions#" />
            </cfif>
            <cfset sanitized = base_name />
        </cfif>

        <!--- Characters to avoid: \ { } ^ % ` ] " > [ ~ < # | --->
        <cfset sanitized = reReplace(sanitized, '[\\{}\^%`\]"><\[~##\|]', '_', 'all') />

        <!--- Characters that require special handling: & $ @ = ; : + , ? / --->
        <cfset sanitized = reReplace(sanitized, '[&\$@=;:\+,\?/]', '_', 'all') />

        <!--- Replace whitespace with underscore --->
        <cfset sanitized = reReplace(sanitized, '\s+', '_', 'all') />

        <!--- Replace ASCII control characters (00-1F hex and 7F) --->
        <cfset sanitized = reReplace(sanitized, '[\x00-\x1F\x7F]', '_', 'all') />

        <!--- Replace non-printable ASCII (128-255 decimal) --->
        <cfset sanitized = reReplace(sanitized, '[\x80-\xFF]', '_', 'all') />

        <!--- Collapse multiple underscores into one --->
        <cfset sanitized = reReplace(sanitized, '_+', '_', 'all') />

        <!--- Trim leading/trailing underscores --->
        <cfset sanitized = reReplace(sanitized, '^_+|_+$', '', 'all') />

        <!--- Truncate if max_base_length specified --->
        <cfif arguments.max_base_length GT 0>
            <cfset sanitized = left(sanitized, arguments.max_base_length) />
            <cfset sanitized = reReplace(sanitized, '^_+|_+$', '', 'all') />
        </cfif>

        <!--- If filename is now empty (edge case), generate a fallback --->
        <cfif not len(sanitized)>
            <cfset sanitized = 'file' />
        </cfif>

        <cfif len(arguments.allowed_extensions) AND len(extension)>
            <cfreturn sanitized & "." & extension />
        </cfif>
        <cfreturn sanitized />
    </cffunction>

</cfcomponent>
