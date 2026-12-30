part of 'connection_page.dart';

class _DexSettings extends StatefulWidget {
  final Future<void> Function() server;
  final Future<void> Function() refresh;
  const _DexSettings({required this.server, required this.refresh});

  @override
  State<_DexSettings> createState() => _DexSettingsState();
}

class _DexSettingsState extends State<_DexSettings> {
  bool? enabled;
  bool busy = false;
  Map<String, dynamic> devices = {};
  String? error;

  @override
  void initState() {
    super.initState();
    run(() async {});
  }

  Future<void> run(Future<void> Function() action) async {
    if (busy) return;
    setState(() {
      busy = true;
      error = null;
    });
    try {
      await action();
      enabled = (await bind.mainGetDexPin()).isNotEmpty;
      devices = jsonDecode(await bind.mainListDexUac()) as Map<String, dynamic>;
    } catch (_) {
      error = 'Не удалось обновить настройки доступа. Проверьте подключение к службе.';
    } finally {
      if (mounted) setState(() => busy = false);
    }
  }

  Future<void> setPin(bool use) async {
    var pin = '';
    if (use) {
      final result = await showDialog<String>(
        context: context,
        builder: (ctx) => StatefulBuilder(builder: (ctx, update) => AlertDialog(
          title: const Text('Задать / изменить PIN'),
          content: TextField(
            autofocus: true,
            obscureText: true,
            enableSuggestions: false,
            autocorrect: false,
            keyboardType: TextInputType.number,
            inputFormatters: [FilteringTextInputFormatter.digitsOnly],
            decoration: const InputDecoration(labelText: 'Постоянный PIN'),
            onChanged: (v) => update(() => pin = v),
          ),
          actions: [
            TextButton(onPressed: () => Navigator.pop(ctx), child: const Text('Отмена')),
            ElevatedButton(
              onPressed: pin.isEmpty || pin.length > 128 ? null : () => Navigator.pop(ctx, pin),
              child: const Text('Сохранить'),
            ),
          ],
        )),
      );
      if (result == null || !mounted) return;
      pin = result;
    }
    await run(() async {
      try {
        await bind.mainSetDexPin(pin: pin);
      } finally {
        await widget.refresh();
      }
    });
  }

  Future<void> resetTrust() async {
    final confirmed = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: const Text('Отозвать доверие у всех устройств?'),
        content: const Text('Для входа без PIN снова потребуется подтверждение.'),
        actions: [
          TextButton(onPressed: () => Navigator.pop(ctx), child: const Text('Отмена')),
          ElevatedButton(onPressed: () => Navigator.pop(ctx, true), child: const Text('Отозвать')),
        ],
      ),
    );
    if (confirmed == true && mounted) await run(() => bind.mainClearDexTrustedDevices());
  }

  @override
  Widget build(BuildContext context) {
    final heading = Theme.of(context).textTheme.titleMedium;
    return AlertDialog(
      title: const Text('Настройки DEX Remote'),
      content: SizedBox(width: 440, child: SingleChildScrollView(child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Text('Основные', style: heading),
          if (isWindows) dexWindowsOptions(),
          const Divider(),
          ListTile(
            contentPadding: EdgeInsets.zero,
            title: Text('Сервер', style: heading),
            subtitle: const Text('Адрес ID-сервера и публичный ключ'),
            trailing: const Icon(Icons.chevron_right),
            onTap: widget.server,
          ),
          const Divider(),
          Text('Безопасность', style: heading),
          if (busy) const LinearProgressIndicator(),
          if (error != null) TextButton(onPressed: () => run(() async {}), child: Text('$error Повторить')),
          CheckboxListTile(
            contentPadding: EdgeInsets.zero,
            controlAffinity: ListTileControlAffinity.leading,
            title: const Text('Использовать PIN'),
            subtitle: const Text('Вход по PIN без подтверждения. При выключении PIN удаляется.'),
            value: enabled == true,
            onChanged: busy || enabled == null ? null : (v) => setPin(v == true),
          ),
          if (enabled == true)
            TextButton(onPressed: busy ? null : () => setPin(true), child: const Text('Задать / изменить PIN')),
          Text('Доверенные устройства', style: heading),
          if (!busy && devices.isEmpty && error == null) const Text('Список пуст'),
          for (final item in devices.entries)
            ListTile(
              contentPadding: EdgeInsets.zero,
              title: Text(item.value['name'] as String),
              subtitle: Text('ID ${item.value["id"]}'),
              trailing: item.value['uac'] == true ? TextButton(
                onPressed: busy ? null : () => run(() => bind.mainRevokeDexUac(id: item.key)),
                child: const Text('Отозвать UAC'),
              ) : const Text('Без UAC'),
            ),
          if (devices.isNotEmpty)
            TextButton(onPressed: busy ? null : resetTrust, child: const Text('Отозвать доверие у всех')),
        ],
      ))),
      actions: [ElevatedButton(onPressed: () => Navigator.pop(context), child: const Text('Готово'))],
    );
  }
}
