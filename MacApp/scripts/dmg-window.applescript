-- dmg-window.applescript - lays out the Media Fixer disk image window (used by build-app.sh --dmg).
--
--   osascript dmg-window.applescript MOUNT APP README BACKGROUND LEFT TOP WIDTH HEIGHT ICONSIZE
--             APP_X APP_Y APPS_X APPS_Y README_X README_Y
--
-- MOUNT is the folder where the read-write image is mounted. The disk is found by that path,
-- never by name, so another disk called "Media Fixer" cannot be changed by mistake.
-- WIDTH/HEIGHT are the window frame (HEIGHT includes the title bar). Positions are icon centres
-- in window points; they must match MacApp/scripts/make-dmg-background.swift. Finder saves the
-- layout in the image's .DS_Store when the window closes; build-app.sh then checks it with
-- dmg-dsstore.py.
on run argv
	set mountPath to item 1 of argv
	set appName to item 2 of argv
	set readMeName to item 3 of argv
	set backgroundName to item 4 of argv
	set winLeft to (item 5 of argv) as integer
	set winTop to (item 6 of argv) as integer
	set winRight to winLeft + ((item 7 of argv) as integer)
	set winBottom to winTop + ((item 8 of argv) as integer)
	set iconSize to (item 9 of argv) as integer
	set appPosition to {(item 10 of argv) as integer, (item 11 of argv) as integer}
	set applicationsPosition to {(item 12 of argv) as integer, (item 13 of argv) as integer}
	set readMePosition to {(item 14 of argv) as integer, (item 15 of argv) as integer}
	if mountPath does not end with "/" then set mountPath to mountPath & "/"

	tell application "Finder"
		set theDisk to item ((POSIX file mountPath) as alias)
		if class of theDisk is not disk then error "Finder does not see a disk at " & mountPath
		open theDisk
		set theWindow to container window of theDisk
		set current view of theWindow to icon view
		set toolbar visible of theWindow to false
		set statusbar visible of theWindow to false
		try
			set pathbar visible of theWindow to false
		end try
		set bounds of theWindow to {winLeft, winTop, winRight, winBottom}

		set viewOptions to icon view options of theWindow
		set arrangement of viewOptions to not arranged
		set icon size of viewOptions to iconSize
		set text size of viewOptions to 13
		set label position of viewOptions to bottom
		set shows item info of viewOptions to false
		set background picture of viewOptions to file (".background:" & backgroundName) of theDisk

		set position of item appName of theDisk to appPosition
		set position of item "Applications" of theDisk to applicationsPosition
		set position of item readMeName of theDisk to readMePosition
		update theDisk without registering applications
		delay 1
		-- Just close it: Finder saves the window and its icon view then. (Closing and reopening,
		-- a common trick, can land in a tab of another window and save default settings instead.)
		close theWindow
	end tell
	return "Finder laid out the window"
end run
