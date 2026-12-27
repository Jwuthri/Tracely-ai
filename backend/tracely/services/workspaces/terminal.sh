export PS1='checkout $ '
clear
printf 'Fieldwork Supply   /   Checkout   ·   Today\n\n'
fold -s -w 98 ISSUE.md
printf '\nFiles in this checkout\n'
ls -1
printf '\n'
