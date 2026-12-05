# rot.sh - rotation helper sourced by bin/shrotate

rot_apply()
{
    n=$(( $1 % 26 ))
    if [ "$2" -eq 1 ]; then
        n=$(( (26 - n) % 26 ))
    fi
    if [ "$n" -eq 0 ]; then
        cat
        return 0
    fi
    lower=abcdefghijklmnopqrstuvwxyz
    upper=ABCDEFGHIJKLMNOPQRSTUVWXYZ
    from_l=$lower
    to_l="$(echo "$lower" | cut -c$((n + 1))-)$(echo "$lower" | cut -c1-$n)"
    from_u=$upper
    to_u="$(echo "$upper" | cut -c$((n + 1))-)$(echo "$upper" | cut -c1-$n)"
    tr "$from_l$from_u" "$to_l$to_u"
}
