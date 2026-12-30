// main window right pane

import 'dart:async';
import 'dart:convert';
import 'dart:math';
import 'dart:io';
import 'package:flutter/services.dart';

import 'package:flutter/material.dart';
import 'package:flutter_hbb/common/widgets/connection_page_title.dart';
import 'package:flutter_hbb/consts.dart';
import 'package:flutter_hbb/desktop/widgets/popup_menu.dart';
import 'package:flutter_hbb/models/state_model.dart';
import 'package:get/get.dart';
import 'package:url_launcher/url_launcher_string.dart';
import 'package:window_manager/window_manager.dart';
import 'package:flutter_hbb/models/peer_model.dart';

import 'desktop_setting_page.dart' show dexWindowsOptions;
import '../../common.dart';
import '../../common/formatter/id_formatter.dart';
import '../../common/widgets/peer_tab_page.dart';
import '../../common/widgets/autocomplete.dart';
import '../../models/platform_model.dart';
import '../../desktop/widgets/material_mod_popup_menu.dart' as mod_menu;

part 'dex_settings.dart';

class OnlineStatusWidget extends StatefulWidget {
  const OnlineStatusWidget({Key? key, this.onSvcStatusChanged})
      : super(key: key);

  final VoidCallback? onSvcStatusChanged;

  @override
  State<OnlineStatusWidget> createState() => _OnlineStatusWidgetState();
}

/// State for the connection page.
class _OnlineStatusWidgetState extends State<OnlineStatusWidget> {
  final _svcStopped = Get.find<RxBool>(tag: 'stop-service');
  final _svcIsUsingPublicServer = true.obs;
  Timer? _updateTimer;

  double get em => 14.0;
  double? get height => bind.isIncomingOnly() ? null : em * 3;

  void onUsePublicServerGuide() {
    const url = "https://rustdesk.com/pricing";
    canLaunchUrlString(url).then((can) {
      if (can) {
        launchUrlString(url);
      }
    });
  }

  @override
  void initState() {
    super.initState();
    _updateTimer = periodic_immediate(Duration(seconds: 1), () async {
      updateStatus();
    });
  }

  @override
  void dispose() {
    _updateTimer?.cancel();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final isIncomingOnly = bind.isIncomingOnly();
    startServiceWidget() => Offstage(
          offstage: !_svcStopped.value,
          child: InkWell(
                  onTap: () async {
                    await start_service(true);
                  },
                  child: Text(translate("Start service"),
                      style: TextStyle(
                          decoration: TextDecoration.underline, fontSize: em)))
              .marginOnly(left: em),
        );

    setupServerWidget() => Flexible(
          child: Offstage(
            offstage: !(!_svcStopped.value &&
                stateGlobal.svcStatus.value == SvcStatus.ready &&
                _svcIsUsingPublicServer.value),
            child: Row(
              crossAxisAlignment: CrossAxisAlignment.center,
              children: [
                Text(', ', style: TextStyle(fontSize: em)),
                Flexible(
                  child: InkWell(
                    onTap: onUsePublicServerGuide,
                    child: Row(
                      children: [
                        Flexible(
                          child: Text(
                            translate('setup_server_tip'),
                            style: TextStyle(
                                decoration: TextDecoration.underline,
                                fontSize: em),
                          ),
                        ),
                      ],
                    ),
                  ),
                )
              ],
            ),
          ),
        );

    basicWidget() => Row(
          crossAxisAlignment: CrossAxisAlignment.center,
          children: [
            Container(
              height: 8,
              width: 8,
              decoration: BoxDecoration(
                borderRadius: BorderRadius.circular(4),
                color: _svcStopped.value ||
                        stateGlobal.svcStatus.value == SvcStatus.connecting
                    ? kColorWarn
                    : (stateGlobal.svcStatus.value == SvcStatus.ready
                        ? Color.fromARGB(255, 50, 190, 166)
                        : Color.fromARGB(255, 224, 79, 95)),
              ),
            ).marginSymmetric(horizontal: em),
            Container(
              width: isIncomingOnly ? 226 : null,
              child: _buildConnStatusMsg(),
            ),
            // stop
            if (!isIncomingOnly) startServiceWidget(),
            // ready && public
            // No need to show the guide if is custom client.
            if (!isIncomingOnly) setupServerWidget(),
          ],
        );

    return Container(
      height: height,
      child: Obx(() => isIncomingOnly
          ? Column(
              children: [
                basicWidget(),
                Align(
                        child: startServiceWidget(),
                        alignment: Alignment.centerLeft)
                    .marginOnly(top: 2.0, left: 22.0),
              ],
            )
          : basicWidget()),
    ).paddingOnly(right: isIncomingOnly ? 8 : 0);
  }

  _buildConnStatusMsg() {
    widget.onSvcStatusChanged?.call();
    return Text(
      _svcStopped.value
          ? translate("Service is not running")
          : stateGlobal.svcStatus.value == SvcStatus.connecting
              ? translate("connecting_status")
              : stateGlobal.svcStatus.value == SvcStatus.notReady
                  ? translate("not_ready_status")
                  : translate('Ready'),
      style: TextStyle(fontSize: em),
    );
  }

  updateStatus() async {
    final status =
        jsonDecode(await bind.mainGetConnectStatus()) as Map<String, dynamic>;
    final statusNum = status['status_num'] as int;
    if (statusNum == 0) {
      stateGlobal.svcStatus.value = SvcStatus.connecting;
    } else if (statusNum == -1) {
      stateGlobal.svcStatus.value = SvcStatus.notReady;
    } else if (statusNum == 1) {
      stateGlobal.svcStatus.value = SvcStatus.ready;
    } else {
      stateGlobal.svcStatus.value = SvcStatus.notReady;
    }
    _svcIsUsingPublicServer.value = await bind.mainIsUsingPublicServer();
    try {
      stateGlobal.videoConnCount.value = status['video_conn_count'] as int;
    } catch (_) {}
  }
}

/// Connection page for connecting to a remote peer.
class ConnectionPage extends StatefulWidget {
  const ConnectionPage({Key? key}) : super(key: key);

  @override
  State<ConnectionPage> createState() => _ConnectionPageState();
}

/// State for the connection page.
class _ConnectionPageState extends State<ConnectionPage>
    with SingleTickerProviderStateMixin, WindowListener {
  /// Controller for the id input bar.
  final _idController = IDTextEditingController();
  int _dexPinRequest = 0;
  String _dexPin = '';
  bool _dexUseRemotePin = false;

  Future<void> _refreshDexPin() async {
    final request = ++_dexPinRequest;
    String value = '';
    try {
      value = await bind.mainGetDexPin();
    } catch (_) {
      debugPrint('DEX PIN settings unavailable');
    }
    if (mounted && request == _dexPinRequest) setState(() => _dexPin = value);
  }

  final _dexAddressController = TextEditingController();
  String? _dexAddressError;
  late Future<List<NetworkInterface>> _dexInterfaces = NetworkInterface.list(type: InternetAddressType.IPv4);

  final RxBool _idInputFocused = false.obs;
  final FocusNode _idFocusNode = FocusNode();
  final TextEditingController _idEditingController = TextEditingController();

  String selectedConnectionType = 'Connect';

  bool isWindowMinimized = false;

  final AllPeersLoader _allPeersLoader = AllPeersLoader();

  // https://github.com/flutter/flutter/issues/157244
  Iterable<Peer> _autocompleteOpts = [];

  final _menuOpen = false.obs;

  @override
  void initState() {
    super.initState();
    if (bind.mainGetAppNameSync() != 'DEXRemote') {
      _allPeersLoader.init(setState);
    } else if (isWindows) {
      _refreshDexPin();
    }
    _idFocusNode.addListener(onFocusChanged);
    if (bind.mainGetAppNameSync() != 'DEXRemote' && _idController.text.isEmpty) {
      WidgetsBinding.instance.addPostFrameCallback((_) async {
        final lastRemoteId = await bind.mainGetLastRemoteId();
        if (lastRemoteId != _idController.id) {
          setState(() {
            _idController.id = lastRemoteId;
          });
        }
      });
    }
    Get.put<TextEditingController>(_idEditingController);
    Get.put<IDTextEditingController>(_idController);
    windowManager.addListener(this);
  }

  @override
  void dispose() {
    _idController.dispose();
    _dexAddressController.dispose();
    windowManager.removeListener(this);
    if (bind.mainGetAppNameSync() != 'DEXRemote') _allPeersLoader.clear();
    _idFocusNode.removeListener(onFocusChanged);
    _idFocusNode.dispose();
    _idEditingController.dispose();
    if (Get.isRegistered<IDTextEditingController>()) {
      Get.delete<IDTextEditingController>();
    }
    if (Get.isRegistered<TextEditingController>()) {
      Get.delete<TextEditingController>();
    }
    super.dispose();
  }

  @override
  void onWindowEvent(String eventName) {
    super.onWindowEvent(eventName);
    if (eventName == 'minimize') {
      isWindowMinimized = true;
    } else if (eventName == 'maximize' || eventName == 'restore') {
      if (isWindowMinimized && isWindows) {
        // windows can't update when minimized.
        Get.forceAppUpdate();
      }
      isWindowMinimized = false;
    }
  }

  @override
  void onWindowEnterFullScreen() {
    // Remove edge border by setting the value to zero.
    stateGlobal.resizeEdgeSize.value = 0;
  }

  @override
  void onWindowLeaveFullScreen() {
    // Restore edge border to default edge size.
    stateGlobal.resizeEdgeSize.value = stateGlobal.isMaximized.isTrue
        ? kMaximizeEdgeSize
        : windowResizeEdgeSize;
  }

  @override
  void onWindowFocus() {
    if (isWindows && bind.mainGetAppNameSync() == 'DEXRemote') _refreshDexPin();
  }

  @override
  void onWindowClose() async {
    super.onWindowClose();
    if (bind.mainGetAppNameSync() == 'DEXRemote' && isWindows) {
      return; // The main tab bar owns the DEX close sequence.
    }
    bind.mainOnMainWindowClose();
  }

  void onFocusChanged() {
    _idInputFocused.value = _idFocusNode.hasFocus;
    if (_idFocusNode.hasFocus) {
      if (_allPeersLoader.needLoad) {
        _allPeersLoader.getAllPeers();
      }

      final textLength = _idEditingController.value.text.length;
      // Select all to facilitate removing text, just following the behavior of address input of chrome.
      _idEditingController.selection =
          TextSelection(baseOffset: 0, extentOffset: textLength);
    }
  }

  @override
  Widget build(BuildContext context) {
    if (bind.mainGetAppNameSync() == 'DEXRemote') return _buildDexConnection(context);
    final isOutgoingOnly = bind.isOutgoingOnly();
    return Column(
      children: [
        Expanded(
            child: Column(
          children: [
            Row(
              children: [
                Flexible(child: _buildRemoteIDTextField(context)),
              ],
            ).marginOnly(top: 22),
            SizedBox(height: 12),
            Divider().paddingOnly(right: 12),
            Expanded(child: PeerTabPage()),
          ],
        ).paddingOnly(left: 12.0)),
        if (!isOutgoingOnly) const Divider(height: 1),
        if (!isOutgoingOnly) OnlineStatusWidget()
      ],
    );
  }

  bool _dexKeyValid(String key) {
    try { return base64Decode(base64.normalize(key)).length == 32; } catch (_) { return false; }
  }

  bool _dexServerConfigured() =>
      bind.mainGetOptionSync(key: 'custom-rendezvous-server').trim().isNotEmpty &&
      _dexKeyValid(bind.mainGetOptionSync(key: 'key').trim());

  Future<void> _dexConfigureServer() async {
    final host = TextEditingController(text: bind.mainGetOptionSync(key: 'custom-rendezvous-server'));
    final key = TextEditingController(text: bind.mainGetOptionSync(key: 'key'));
    const spacing = 16.0;
    final buttonShape = RoundedRectangleBorder(borderRadius: BorderRadius.circular(8));
    final buttonSize = const Size(144, 40);
    InputDecoration fieldDecoration(String label, {String? hint}) => InputDecoration(
      labelText: label, hintText: hint,
      border: OutlineInputBorder(borderRadius: BorderRadius.circular(8)),
      contentPadding: const EdgeInsets.symmetric(horizontal: 14, vertical: 14),
    );
    String? error;
    bool saving = false;
    bool saved = false;
    await showDialog<void>(
      context: context,
      barrierDismissible: false,
      builder: (ctx) => StatefulBuilder(builder: (ctx, update) => AlertDialog(
        shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(12)),
        titlePadding: const EdgeInsets.fromLTRB(24, 24, 24, 0),
        contentPadding: const EdgeInsets.fromLTRB(24, 16, 24, 16),
        actionsPadding: const EdgeInsets.fromLTRB(24, 0, 24, 24),
        actionsAlignment: MainAxisAlignment.center,
        actionsOverflowAlignment: OverflowBarAlignment.center,
        title: const Text('Сервер DEX Remote'),
        content: SizedBox(width: 420, child: SingleChildScrollView(child: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            const Text('Введите адрес своего RustDesk Server OSS и его публичный ключ id_ed25519.pub. Пустые поля отключают подключения по номеру.'),
            const SizedBox(height: spacing),
            TextField(controller: host, enabled: !saving, decoration: fieldDecoration('Адрес ID-сервера', hint: 'remote.example.com:21116')),
            const SizedBox(height: spacing),
            TextField(controller: key, enabled: !saving, decoration: fieldDecoration('Публичный ключ сервера')),
            if (error != null) Padding(padding: const EdgeInsets.only(top: 8), child: Text(error!, style: TextStyle(color: MyTheme.dexError(ctx)))),
            if (saving) const LinearProgressIndicator(),
          ],
        ))),
        actions: [
          OutlinedButton(style: OutlinedButton.styleFrom(fixedSize: buttonSize, shape: buttonShape), onPressed: saving ? null : () => Navigator.pop(ctx), child: const Text('Отмена')),
          ElevatedButton(style: ElevatedButton.styleFrom(fixedSize: buttonSize, shape: buttonShape), onPressed: saving ? null : () async {
            final h = host.text.trim();
            final k = key.text.trim();
            if ((h.isEmpty != k.isEmpty) || (h.isNotEmpty && (!_dexKeyValid(k) || RegExp(r'[\s/@?#]').hasMatch(h)))) {
              update(() => error = 'Укажите адрес сервера и корректный публичный ключ.');
              return;
            }
            update(() { saving = true; error = null; });
            try {
              final options = Map<String, dynamic>.from(jsonDecode(await bind.mainGetOptions()) as Map);
              options['custom-rendezvous-server'] = h;
              options['key'] = k;
              options['relay-server'] = '';
              options['api-server'] = '';
              await bind.mainSetOptions(json: jsonEncode(options));
              saved = true;
              if (ctx.mounted) Navigator.pop(ctx);
            } catch (_) {
              if (ctx.mounted) update(() { saving = false; error = 'Не удалось сохранить параметры сервера.'; });
            }
          }, child: const Text('Сохранить')),
        ],
      )),
    );
    host.dispose();
    key.dispose();
    if (saved && mounted) {
      setState(() {});
      await showDialog<void>(context: context, builder: (ctx) => AlertDialog(
        title: const Text('Настройки сохранены'),
        content: const Text('Закройте и снова запустите DEX Remote для применения настроек сервера.'),
        actionsAlignment: MainAxisAlignment.center,
        actions: [ElevatedButton(style: ElevatedButton.styleFrom(fixedSize: buttonSize, shape: buttonShape), onPressed: () => Navigator.pop(ctx), child: const Text('ОК'))],
      ));
    }
  }

  Widget _buildDexConnection(BuildContext context) {
    void open(bool files) {
      final address = _dexAddressController.text.trim().replaceAll(' ', '');
      final ip = InternetAddress.tryParse(address);
      final isId = RegExp(r'^[0-9]+$').hasMatch(address);
      if (ip == null && !isId) {
        setState(() => _dexAddressError = 'Введите номер компьютера или IP-адрес');
        return;
      }
      if (ip == null && !_dexServerConfigured()) {
        setState(() => _dexAddressError = 'Сначала настройте сервер DEX Remote');
        return;
      }
      setState(() => _dexAddressError = null);
      connect(context, address, isFileTransfer: files, loginMethod: _dexUseRemotePin ? '' : 'request-approval');
    }

    return AnimatedBuilder(
      animation: gFFI.serverModel,
      builder: (context, _) {
        final model = gFFI.serverModel;
        final rawId = model.serverId.text.replaceAll(' ', '');
        final hasId = RegExp(r'^[0-9]+$').hasMatch(rawId);
        final configured = _dexServerConfigured();
        final online = configured && model.connectStatus > 0;
        final status = !configured ? 'Сервер не настроен • доступ по IP' : online ? 'Сервер подключён' : model.connectStatus < 0 ? 'Сервер недоступен' : 'Подключение к серверу…';
        final statusColor = !configured ? MyTheme.dexNeutral(context) : online ? MyTheme.dexSuccess(context) : model.connectStatus < 0 ? MyTheme.dexError(context) : MyTheme.dexWait(context);
        return SingleChildScrollView(
          padding: const EdgeInsets.fromLTRB(22, 14, 22, 14),
          child: Center(child: ConstrainedBox(
            constraints: const BoxConstraints(maxWidth: 480),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                Row(children: [
                  Container(width: 32, height: 32, decoration: BoxDecoration(color: MyTheme.accent, borderRadius: BorderRadius.circular(8)), child: const Center(child: Text('DR', style: TextStyle(color: Colors.white, fontWeight: FontWeight.bold)))),
                  const SizedBox(width: 10),
                  Text('DEX Remote', style: Theme.of(context).textTheme.titleLarge),
                  const Spacer(),
                  IconButton(onPressed: () async {
                    await showDialog<void>(
                      context: context,
                      builder: (_) => _DexSettings(server: _dexConfigureServer, refresh: _refreshDexPin),
                    );
                  }, tooltip: 'Настройки', icon: const Icon(Icons.settings_outlined)),
                ]),
                const SizedBox(height: 10),
                Container(
                  decoration: BoxDecoration(color: Theme.of(context).cardColor, borderRadius: BorderRadius.circular(12)),
                  padding: const EdgeInsets.all(14),
                  child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                    const Text('Ваш номер компьютера'),
                    Row(children: [
                      Expanded(child: SelectableText(hasId ? model.serverId.text : '—', style: const TextStyle(fontSize: 28, fontWeight: FontWeight.w600))),
                      IconButton(onPressed: hasId ? () => Clipboard.setData(ClipboardData(text: rawId)) : null, tooltip: 'Копировать номер', icon: const Icon(Icons.copy_outlined, color: MyTheme.accent)),
                      IconButton(
                        onPressed: hasId
                            ? () async {
                                final confirmed = await showDialog<bool>(
                                  context: context,
                                  builder: (ctx) => AlertDialog(
                                    title: const Text('Сменить ID компьютера?'),
                                    content: const Text(
                                      'Будет создан новый номер компьютера. '
                                      'UUID устройства, криптографические ключи и PIN останутся прежними. '
                                      'Перед сменой отключите все активные подключения. '
                                      'Для регистрации нового номера потребуется перезапустить DEX Remote.',
                                    ),
                                    actions: [
                                      TextButton(
                                        onPressed: () => Navigator.pop(ctx, false),
                                        child: const Text('Отмена'),
                                      ),
                                      ElevatedButton(
                                        onPressed: () => Navigator.pop(ctx, true),
                                        child: const Text('Сменить ID'),
                                      ),
                                    ],
                                  ),
                                );
                                if (confirmed != true || !context.mounted) return;
                                try {
                                  final changed = await bind.mainUpdateId();
                                  if (!changed) {
                                    if (!context.mounted) return;
                                    ScaffoldMessenger.of(context).showSnackBar(
                                      const SnackBar(content: Text('Смена ID не подтверждена. Проверьте подключения и текущий ID.')),
                                    );
                                    return;
                                  }
                                  final newId = await bind.mainGetMyId();
                                  if (!context.mounted) return;
                                  setState(() {
                                    model.serverId.text = newId;
                                  });
                                  ScaffoldMessenger.of(context).showSnackBar(
                                    const SnackBar(
                                      content: Text('Сервер подтвердил новый ID.'),
                                    ),
                                  );
                                } catch (e) {
                                  if (!context.mounted) return;
                                  ScaffoldMessenger.of(context).showSnackBar(
                                    SnackBar(content: Text('Не удалось сменить ID: $e')),
                                  );
                                }
                              }
                            : null,
                        tooltip: 'Сменить ID',
                        icon: const Icon(Icons.refresh, color: MyTheme.accent),
                      ),
                    ]),
                    if (_dexPin.isNotEmpty)
                      SelectableText('PIN  $_dexPin', style: const TextStyle(fontSize: 17)),
                    Row(children: [
                      Icon(Icons.circle, size: 9, color: statusColor),
                      const SizedBox(width: 8),
                      Expanded(child: Text(status, style: TextStyle(color: statusColor))),
                    ]),
                    const SizedBox(height: 5),
                    FutureBuilder<List<NetworkInterface>>(
                      future: _dexInterfaces,
                      builder: (ctx, snapshot) {
                        final ips = (snapshot.data ?? <NetworkInterface>[]).expand((i) => i.addresses).map((a) => a.address).toSet().toList();
                        return Wrap(spacing: 8, runSpacing: 0, children: [
                          for (final ip in ips) InkWell(onTap: () => Clipboard.setData(ClipboardData(text: ip)), child: Text(ip, style: TextStyle(color: MyTheme.dexInfo(ctx), fontSize: 12))),
                          InkWell(onTap: () => setState(() => _dexInterfaces = NetworkInterface.list(type: InternetAddressType.IPv4)), child: const Icon(Icons.refresh, size: 15)),
                        ]);
                      },
                    ),
                  ]),
                ),
                const SizedBox(height: 14),
                TextField(
                  controller: _dexAddressController,
                  autocorrect: false,
                  enableSuggestions: false,
                  decoration: InputDecoration(labelText: 'Номер компьютера или IP', errorText: _dexAddressError),
                  onSubmitted: (_) => open(false),
                ),
                const SizedBox(height: 10),
                CheckboxListTile(
                  value: _dexUseRemotePin,
                  onChanged: (v) => setState(() => _dexUseRemotePin = v == true),
                  title: const Text('Подключиться по PIN'),
                  controlAffinity: ListTileControlAffinity.leading,
                  contentPadding: EdgeInsets.zero,
                  dense: true,
                ),
                SizedBox(height: 38, child: ElevatedButton.icon(onPressed: () => open(false), icon: const Icon(Icons.monitor_outlined), label: const Text('Подключиться'))),
                const SizedBox(height: 8),
                SizedBox(height: 36, child: OutlinedButton.icon(onPressed: () => open(true), icon: const Icon(Icons.folder_open), label: const Text('Передача файлов'))),
                const SizedBox(height: 10),
                Text('Без PIN новое устройство требует подтверждения. Прямой IP — только доверенная LAN или защищённая VPN.', style: TextStyle(fontSize: 12, color: MyTheme.dexInfo(context))),
                const SizedBox(height: 6),
                Text('DEX Remote 1.3 • На базе RustDesk', style: TextStyle(fontSize: 11, color: MyTheme.dexNeutral(context))),
              ],
            ),
          )),
        );
      },
    );
  }

  /// Callback for the connect button.
  /// Connects to the selected peer.
  void onConnect(
      {bool isFileTransfer = false,
      bool isViewCamera = false,
      bool isTerminal = false,
      bool isTcpTunneling = false}) {
    var id = _idController.id;
    connect(context, id,
        isFileTransfer: isFileTransfer,
        isViewCamera: isViewCamera,
        isTerminal: isTerminal,
        isTcpTunneling: isTcpTunneling);
  }

  MenuEntrySubMenu<String> _requestApprovalMenu(BuildContext context) {
    MenuEntryButton<String> action(String title,
            {bool isFileTransfer = false,
            bool isViewCamera = false,
            bool isTerminal = false,
            bool isTcpTunneling = false}) =>
        MenuEntryButton<String>(
          childBuilder: (style) => Text(translate(title), style: style),
          proc: () => connect(context, _idController.id,
              loginMethod: 'request-approval',
              isFileTransfer: isFileTransfer,
              isViewCamera: isViewCamera,
              isTerminal: isTerminal,
              isTcpTunneling: isTcpTunneling),
          padding: EdgeInsets.symmetric(horizontal: kDesktopMenuPadding.left),
          dismissOnClicked: true,
        );

    return MenuEntrySubMenu<String>(
      text: translate('Request approval'),
      dismissParentOnCanceled: true,
      padding: EdgeInsets.symmetric(horizontal: kDesktopMenuPadding.left),
      arrowScale: MenuConfig.iconScale,
      entries: [
        action('Connect'),
        action('Transfer file', isFileTransfer: true),
        if (!isViewCameraMenuHidden()) action('View camera', isViewCamera: true),
        if (!isTerminalMenuHidden())
          action('${translate('Terminal')} (beta)', isTerminal: true),
        if (isDesktop && !isTcpTunnelingMenuHidden())
          action('TCP tunneling', isTcpTunneling: true),
      ],
    );
  }

  /// UI for the remote ID TextField.
  /// Search for a peer.
  Widget _buildRemoteIDTextField(BuildContext context) {
    var w = Container(
      width: 320 + 20 * 2,
      padding: const EdgeInsets.fromLTRB(20, 24, 20, 22),
      decoration: BoxDecoration(
          borderRadius: const BorderRadius.all(Radius.circular(13)),
          border: Border.all(color: Theme.of(context).colorScheme.background)),
      child: Ink(
        child: Column(
          children: [
            getConnectionPageTitle(context, false).marginOnly(bottom: 15),
            Row(
              children: [
                Expanded(
                    child: RawAutocomplete<Peer>(
                  optionsBuilder: (TextEditingValue textEditingValue) {
                    if (textEditingValue.text == '') {
                      _autocompleteOpts = const Iterable<Peer>.empty();
                    } else if (_allPeersLoader.peers.isEmpty &&
                        !_allPeersLoader.isPeersLoaded) {
                      Peer emptyPeer = Peer(
                        id: '',
                        username: '',
                        hostname: '',
                        alias: '',
                        platform: '',
                        tags: [],
                        hash: '',
                        password: '',
                        forceAlwaysRelay: false,
                        rdpPort: '',
                        rdpUsername: '',
                        loginName: '',
                        device_group_name: '',
                        note: '',
                      );
                      _autocompleteOpts = [emptyPeer];
                    } else {
                      String textWithoutSpaces =
                          textEditingValue.text.replaceAll(" ", "");
                      if (int.tryParse(textWithoutSpaces) != null) {
                        textEditingValue = TextEditingValue(
                          text: textWithoutSpaces,
                          selection: textEditingValue.selection,
                        );
                      }
                      String textToFind = textEditingValue.text.toLowerCase();
                      _autocompleteOpts = _allPeersLoader.peers
                          .where((peer) =>
                              peer.id.toLowerCase().contains(textToFind) ||
                              peer.username
                                  .toLowerCase()
                                  .contains(textToFind) ||
                              peer.hostname
                                  .toLowerCase()
                                  .contains(textToFind) ||
                              peer.alias.toLowerCase().contains(textToFind))
                          .toList();
                      _allPeersLoader.queryOnlines(_autocompleteOpts);
                    }
                    return _autocompleteOpts;
                  },
                  focusNode: _idFocusNode,
                  textEditingController: _idEditingController,
                  fieldViewBuilder: (
                    BuildContext context,
                    TextEditingController fieldTextEditingController,
                    FocusNode fieldFocusNode,
                    VoidCallback onFieldSubmitted,
                  ) {
                    updateTextAndPreserveSelection(
                        fieldTextEditingController, _idController.text);
                    return Obx(() => TextField(
                          autocorrect: false,
                          enableSuggestions: false,
                          keyboardType: TextInputType.visiblePassword,
                          focusNode: fieldFocusNode,
                          style: const TextStyle(
                            fontFamily: 'WorkSans',
                            fontSize: 22,
                            height: 1.4,
                          ),
                          maxLines: 1,
                          cursorColor:
                              Theme.of(context).textTheme.titleLarge?.color,
                          decoration: InputDecoration(
                              filled: false,
                              counterText: '',
                              hintText: _idInputFocused.value
                                  ? null
                                  : translate('Enter Remote ID'),
                              contentPadding: const EdgeInsets.symmetric(
                                  horizontal: 15, vertical: 13)),
                          controller: fieldTextEditingController,
                          inputFormatters: [IDTextInputFormatter()],
                          onChanged: (v) {
                            _idController.id = v;
                          },
                          onSubmitted: (_) {
                            onConnect();
                          },
                        ).workaroundFreezeLinuxMint());
                  },
                  onSelected: (option) {
                    setState(() {
                      _idController.id = option.id;
                      FocusScope.of(context).unfocus();
                    });
                  },
                  optionsViewBuilder: (BuildContext context,
                      AutocompleteOnSelected<Peer> onSelected,
                      Iterable<Peer> options) {
                    options = _autocompleteOpts;
                    double maxHeight = options.length * 50;
                    if (options.length == 1) {
                      maxHeight = 52;
                    } else if (options.length == 3) {
                      maxHeight = 146;
                    } else if (options.length == 4) {
                      maxHeight = 193;
                    }
                    maxHeight = maxHeight.clamp(0, 200);

                    return Align(
                      alignment: Alignment.topLeft,
                      child: Container(
                          decoration: BoxDecoration(
                            boxShadow: [
                              BoxShadow(
                                color: Colors.black.withOpacity(0.3),
                                blurRadius: 5,
                                spreadRadius: 1,
                              ),
                            ],
                          ),
                          child: ClipRRect(
                              borderRadius: BorderRadius.circular(5),
                              child: Material(
                                elevation: 4,
                                child: ConstrainedBox(
                                  constraints: BoxConstraints(
                                    maxHeight: maxHeight,
                                    maxWidth: 319,
                                  ),
                                  child: _allPeersLoader.peers.isEmpty &&
                                          !_allPeersLoader.isPeersLoaded
                                      ? Container(
                                          height: 80,
                                          child: Center(
                                            child: CircularProgressIndicator(
                                              strokeWidth: 2,
                                            ),
                                          ))
                                      : Padding(
                                          padding:
                                              const EdgeInsets.only(top: 5),
                                          child: ListView(
                                            children: options
                                                .map((peer) =>
                                                    AutocompletePeerTile(
                                                        onSelect: () =>
                                                            onSelected(peer),
                                                        peer: peer))
                                                .toList(),
                                          ),
                                        ),
                                ),
                              ))),
                    );
                  },
                )),
              ],
            ),
            Padding(
              padding: const EdgeInsets.only(top: 13.0),
              child: Row(mainAxisAlignment: MainAxisAlignment.end, children: [
                SizedBox(
                  height: 28.0,
                  child: ElevatedButton(
                    onPressed: () {
                      onConnect();
                    },
                    child: Text(translate("Connect")),
                  ),
                ),
                const SizedBox(width: 8),
                Container(
                  height: 28.0,
                  width: 28.0,
                  decoration: BoxDecoration(
                    border: Border.all(color: Theme.of(context).dividerColor),
                    borderRadius: BorderRadius.circular(8),
                  ),
                  child: Center(
                    child: StatefulBuilder(
                      builder: (context, setState) {
                        var offset = Offset(0, 0);
                        return Obx(() => InkWell(
                              child: _menuOpen.value
                                  ? Transform.rotate(
                                      angle: pi,
                                      child: Icon(IconFont.more, size: 14),
                                    )
                                  : Icon(IconFont.more, size: 14),
                              onTapDown: (e) {
                                offset = e.globalPosition;
                              },
                              onTap: () async {
                                _menuOpen.value = true;
                                final x = offset.dx;
                                final y = offset.dy;
                                await mod_menu
                                    .showMenu(
                                  context: context,
                                  position: RelativeRect.fromLTRB(x, y, x, y),
                                  items: [
                                    (
                                      'Transfer file',
                                      () => onConnect(isFileTransfer: true)
                                    ),
                                    if (!isViewCameraMenuHidden())
                                      (
                                        'View camera',
                                        () => onConnect(isViewCamera: true)
                                      ),
                                    if (!isTerminalMenuHidden())
                                      (
                                        '${translate('Terminal')} (beta)',
                                        () => onConnect(isTerminal: true)
                                      ),
                                    // `connect` routes this through the
                                    // desktop path only; the peer card gates
                                    // it the same way.
                                    if (isDesktop && !isTcpTunnelingMenuHidden())
                                      (
                                        'TCP tunneling',
                                        () => onConnect(isTcpTunneling: true)
                                      ),
                                  ]
                                      .map<MenuEntryBase<String>>(
                                          (e) => MenuEntryButton<String>(
                                            childBuilder: (TextStyle? style) =>
                                                Text(
                                              translate(e.$1),
                                              style: style,
                                            ),
                                            proc: () => e.$2(),
                                            padding: EdgeInsets.symmetric(
                                                horizontal:
                                                    kDesktopMenuPadding.left),
                                            dismissOnClicked: true,
                                          ))
                                      .followedBy([
                                        MenuEntryDivider<String>(),
                                        _requestApprovalMenu(context),
                                      ])
                                      .map((e) => e.build(
                                          context,
                                          const MenuConfig(
                                              commonColor: CustomPopupMenuTheme
                                                  .commonColor,
                                              height:
                                                  CustomPopupMenuTheme.height,
                                              dividerHeight:
                                                  CustomPopupMenuTheme
                                                      .dividerHeight)))
                                      .expand((i) => i)
                                      .toList(),
                                  elevation: 8,
                                )
                                    .then((_) {
                                  _menuOpen.value = false;
                                });
                              },
                            ));
                      },
                    ),
                  ),
                ),
              ]),
            ),
          ],
        ),
      ),
    );
    return Container(
        constraints: const BoxConstraints(maxWidth: 600), child: w);
  }
}
