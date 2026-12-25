<cfoutput>#structKeyExists(session, "auth") ? "auth" : "no auth"#, #structKeyExists(session, "signin") ? "signin" : "no signin"#</cfoutput>
