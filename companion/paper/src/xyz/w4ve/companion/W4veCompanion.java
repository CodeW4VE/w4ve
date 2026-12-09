package xyz.w4ve.companion;

import java.util.ArrayList;
import java.util.Arrays;
import java.util.Collections;
import java.util.List;

import org.bukkit.Bukkit;
import org.bukkit.command.Command;
import org.bukkit.command.CommandSender;
import org.bukkit.command.TabExecutor;
import org.bukkit.entity.Player;
import org.bukkit.plugin.java.JavaPlugin;
import org.bukkit.util.StringUtil;

/**
 * {@code /w4ve}: the same as typing {@code !!w4ve} in chat, without the chat.
 *
 * <p>The guardian already understands a player typing {@code !!w4ve status}: it reads the
 * line in the log, checks {@code permission.yml} and answers that player with tellraw. A slash
 * command never reaches the log as chat, so this plugin writes the line for it:
 * {@code [w4ve-companion] <Player> !!w4ve status}. The guardian treats that exactly like the
 * player typing it, and nobody else sees it.
 *
 * <p>Nothing is decided here. Who may do what is the guardian's call, so the permission list
 * lives in one place and this plugin cannot drift from it.
 *
 * <p>The logger prefix is the plugin's name, {@code w4ve-companion}. The hyphen is on purpose:
 * no Minecraft name can hold one, so {@code /say} from an op cannot forge the line.
 */
public final class W4veCompanion extends JavaPlugin implements TabExecutor {

    private static final List<String> FIRST = Arrays.asList(
            "status", "plugin", "permission", "refresh", "reload");
    private static final List<String> PLUGIN = Arrays.asList(
            "list", "reload", "load", "unload", "enable", "disable");
    private static final List<String> PERMISSION = Arrays.asList("list", "set", "remove");
    private static final List<String> LEVELS = Arrays.asList(
            "guest", "user", "helper", "admin", "owner");

    @Override
    public void onEnable() {
        var command = getCommand("w4ve");
        if (command == null) {
            getLogger().warning("plugin.yml has no w4ve command; nothing to do");
            return;
        }
        command.setExecutor(this);
        command.setTabCompleter(this);
    }

    @Override
    public boolean onCommand(CommandSender sender, Command command, String label, String[] args) {
        String line = "!!w4ve" + (args.length == 0 ? "" : " " + String.join(" ", args));
        if (!(sender instanceof Player)) {
            // The console is the guardian's own stdin: it reads `!!w4ve` there directly.
            sender.sendMessage("From the console, type " + line + " (W4VE reads it there).");
            return true;
        }
        Player player = (Player) sender;
        // Chat cannot carry line breaks, but a command block or another plugin could hand us
        // anything: one line, always, or the guardian would read the rest as server output.
        String clean = line.replaceAll("[\\r\\n]+", " ");
        getLogger().info("<" + player.getName() + "> " + clean);
        return true;
    }

    @Override
    public List<String> onTabComplete(CommandSender sender, Command command, String alias, String[] args) {
        List<String> options;
        if (args.length == 1) {
            options = FIRST;
        } else if (args.length == 2 && args[0].equalsIgnoreCase("plugin")) {
            options = PLUGIN;
        } else if (args.length == 2 && args[0].equalsIgnoreCase("reload")) {
            options = Collections.singletonList("all");
        } else if (args.length == 2 && args[0].equalsIgnoreCase("permission")) {
            options = PERMISSION;
        } else if (args.length == 3 && args[0].equalsIgnoreCase("permission")
                && (args[1].equalsIgnoreCase("set") || args[1].equalsIgnoreCase("remove"))) {
            options = new ArrayList<>();
            for (Player online : Bukkit.getOnlinePlayers()) {
                options.add(online.getName());
            }
        } else if (args.length == 4 && args[0].equalsIgnoreCase("permission")
                && args[1].equalsIgnoreCase("set")) {
            options = LEVELS;
        } else {
            return Collections.emptyList();
        }
        return StringUtil.copyPartialMatches(args[args.length - 1], options, new ArrayList<>());
    }
}
