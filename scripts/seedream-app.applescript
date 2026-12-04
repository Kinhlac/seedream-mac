-- seedream.app for macOS. setup-mac.sh compiles this into a stay-open applet
-- in ~/Applications and puts it in the Dock.
--
-- Opening the app starts seedream and opens it in the web browser. While
-- seedream runs, the app stays in the Dock: click its icon to open seedream
-- again, and quit the app (Command-Q, or right-click the icon) to stop it.
--
-- seedream-mac.sh does the work; this only connects it to the Dock.
-- Use no properties: an applet saves changed properties into its own bundle,
-- which would break the bundle's code signature.

on run
	try
		my control("start")
	on error theError
		my showProblem(theError)
		quit
		return
	end try
	my openSeedream()
end run

on reopen
	my openSeedream()
end reopen

on idle
	try
		my control("running")
	on error
		my showProblem("seedream stopped unexpectedly. Click Show Log for details, then open seedream again.")
		quit
	end try
	return 5
end idle

on quit
	set videoCount to 0
	try
		set videoCount to (my control("jobs")) as integer
	end try
	if videoCount > 0 then
		set theQuestion to (videoCount as text) & " video(s) are still being made." & return & return & "If you quit now, they keep going at OpenRouter and are saved the next time you open seedream."
		set theAnswer to button returned of (display dialog theQuestion with title "seedream" buttons {"Keep Running", "Quit seedream"} default button "Keep Running" with icon caution)
		if theAnswer is "Keep Running" then return
	end if
	try
		my control("stop")
	end try
	continue quit
end quit

on control(theCommand)
	return do shell script "/bin/bash \"$HOME/Library/Application Support/seedream/app/scripts/seedream-mac.sh\" " & theCommand
end control

on openSeedream()
	try
		my control("open")
	end try
end openSeedream

on showProblem(theMessage)
	set theAnswer to button returned of (display dialog theMessage with title "seedream" buttons {"Show Log", "OK"} default button "OK" with icon caution)
	if theAnswer is "Show Log" then
		try
			my control("log")
		end try
	end if
end showProblem
