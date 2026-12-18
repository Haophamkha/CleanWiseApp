import json, os, sys, shutil
data = None
for dp, dn, fn in os.walk(os.getcwd()):
    dn[:] = [x for x in dn if x not in ('.venv','node_modules','.git','__pycache__','.next')]
    if os.path.basename(dp) == 'data' and 'help_articles.json' in fn and os.path.basename(os.path.dirname(dp)) == 'chatbot':
        data = dp; break
if not data: sys.exit('Khong tim thay chatbot/data')
print('DATA DIR:', data)
TODAY = '2026-12-18'

def load(n):
    with open(os.path.join(data, n), encoding='utf-8-sig') as f: return json.load(f)
def save(n, obj):
    p = os.path.join(data, n)
    if not os.path.exists(p + '.bak'): shutil.copy(p, p + '.bak')
    with open(p, 'w', encoding='utf-8', newline='\n') as f:
        json.dump(obj, f, ensure_ascii=False, indent=2); f.write('\n')
def contains(o, s):
    if isinstance(o, str): return s in o
    if isinstance(o, list): return any(contains(x, s) for x in o)
    if isinstance(o, dict): return any(contains(v, s) for v in o.values())
    return False
def rep(o, old, new):
    if isinstance(o, str):
        c = o.count(old)
        return (o.replace(old, new), c) if c else (o, 0)
    if isinstance(o, list):
        out, t = [], 0
        for x in o:
            y, c = rep(x, old, new); out.append(y); t += c
        return out, t
    if isinstance(o, dict):
        out, t = {}, 0
        for k, v in o.items():
            y, c = rep(v, old, new); out[k] = y; t += c
        return out, t
    return o, 0

def patch(fname, edits, new_articles=None, slug_rename=None):
    arts = load(fname); changed = set()
    if slug_rename:
        for i, a in enumerate(arts):
            if a.get('slug') == slug_rename[0]:
                a['slug'] = slug_rename[1]; changed.add(i); print('  RENAME slug', slug_rename)
    for old, new in edits:
        if contains(arts, new):
            print('  SKIP (da ap dung):', old[:50]); continue
        tot = 0
        for i, a in enumerate(arts):
            a2, c = rep(a, old, new)
            if c: arts[i] = a2; changed.add(i); tot += c
        print(('  OK  ' if tot else '  WARN khong tim thay: ') + old[:60] + (' x%d' % tot if tot else ''))
    for i in changed:
        arts[i]['version'] = int(arts[i].get('version', 1)) + 1
        arts[i]['effective_from'] = TODAY
    for na in (new_articles or []):
        if any(a.get('slug') == na['slug'] for a in arts):
            print('  SKIP bai co san:', na['slug']); continue
        arts.append(na); print('  ADD bai moi:', na['slug'])
    save(fname, arts)

def art(slug, title, summary, sections, keywords, role):
    return {'slug': slug, 'version': 1, 'title': title, 'summary': summary,
            'sections': [{'heading': h, 'text': t} for h, t in sections],
            'keywords': keywords, 'source_document': 'N144_HeThongQuanLyVeSinh.docx (muc 1.5, 3.1, bang quy tac nghiep vu)',
            'role': role, 'effective_from': TODAY}

# ---------- customer_booking_guide.json ----------
print('customer_booking_guide.json')
patch('customer_booking_guide.json', [
 ('Chọn giờ và phút trong khung giờ hiển thị, rồi chạm dấu ✓ ở góc trên bên phải của bảng chọn để lưu.',
  'Chọn giờ và phút trong khung giờ hiển thị, rồi chạm dấu ✓ ở góc trên bên phải của bảng chọn để lưu. Giờ bắt đầu chỉ nhận từ 08:00 đến 18:00 và phải đặt trước giờ làm tối thiểu 2 giờ; có thể chọn ngay trong ngày hôm nay nếu còn đủ thời gian.'),
 ('Mở Giờ bắt đầu, chọn giờ/phút và chạm dấu ✓ để lưu.',
  'Mở Giờ bắt đầu, chọn giờ/phút và chạm dấu ✓ để lưu (giờ bắt đầu từ 08:00 đến 18:00, đặt trước tối thiểu 2 giờ).'),
 ('Chọn Thời hạn gói rồi nhấn Đặt dịch vụ khi thông tin hợp lệ.',
  'Chọn Thời hạn gói (1 tháng = 4 tuần, 2 tháng = 8 tuần, 3 tháng = 12 tuần, 6 tháng = 24 tuần; chiết khấu lần lượt 0%, 5%, 10%, 20%) rồi nhấn Đặt dịch vụ khi thông tin hợp lệ.'),
 ('Với dịch vụ một lần, chọn ngày giờ ở tương lai.',
  'Với dịch vụ một lần, chọn ngày giờ ở tương lai, trong khung 08:00-18:00 và cách hiện tại tối thiểu 2 giờ.'),
 ('Gửi yêu cầu chưa đồng nghĩa nhân viên đã nhận việc; kiểm tra kết quả trong đơn.',
  'Gửi yêu cầu chưa đồng nghĩa nhân viên đã nhận việc; kiểm tra kết quả trong đơn. Nhân viên được chọn có 1 giờ để nhận; nếu từ chối hoặc hết thời gian, đơn được mở cho các nhân viên khác và bạn được thông báo.'),
])

# ---------- customer_payment_guide.json ----------
print('customer_payment_guide.json')
patch('customer_payment_guide.json', [
 ('Nhập số tiền hoặc chọn mức gợi ý. Kiểm tra giới hạn đang hiển thị rồi chạm Tiếp tục thanh toán.',
  'Nhập số tiền hoặc chọn mức gợi ý. Mỗi lần nạp từ 2.000 đến 20.000.000 đồng; tối đa 5 lệnh nạp đang chờ cùng lúc; liên kết nạp tiền có hiệu lực 15 phút. Kiểm tra giới hạn đang hiển thị rồi chạm Tiếp tục thanh toán.'),
 ('Nhập số tiền theo số dư và giới hạn trên app, kiểm tra lại rồi chọn Gửi mã OTP.',
  'Nhập số tiền theo số dư: mỗi lần rút từ 2.000 đến 2.000.000 đồng, tối đa 5.000.000 đồng mỗi ngày (nhân viên phải giữ lại tối thiểu 400.000 đồng trong ví làm tiền ký quỹ). Kiểm tra lại rồi chọn Gửi mã OTP.'),
 ('Nhập mã 6 số gửi tới email, kiểm tra lại',
  'Nhập mã 6 số gửi tới email (mã có hiệu lực 5 phút, nhập sai tối đa 5 lần, chỉ gửi lại sau 60 giây), kiểm tra lại'),
 ('Kiểm tra đúng ngân hàng, số tài khoản và trạng thái đủ điều kiện nhận tiền.',
  'Kiểm tra đúng ngân hàng, số tài khoản và trạng thái đủ điều kiện nhận tiền. Tài khoản ngân hàng mới thêm phải chờ 24 giờ mới được dùng để rút tiền.'),
 ('Kiểm tra trạng thái cuối trong danh sách.',
  'Kiểm tra trạng thái cuối trong danh sách. Tài khoản mới thêm phải chờ 24 giờ mới được dùng để rút tiền.'),
 ('Sau khi tạo đơn, xem phần thanh toán trong chi tiết đơn.',
  'Sau khi tạo đơn, xem phần thanh toán trong chi tiết đơn. Sau buổi làm, nhân viên xác nhận đã thu tiền; nếu sau 2 giờ chưa xác nhận hệ thống nhắc nhở, sau 24 giờ hệ thống tự xử lý khoản đang chờ xác nhận.'),
])

# ---------- customer_app_guide.json ----------
print('customer_app_guide.json')
patch('customer_app_guide.json', [
 ('Không chia sẻ mật khẩu hoặc mã xác thực.',
  'Không chia sẻ mật khẩu hoặc mã xác thực. Phiên đăng nhập có hiệu lực tối đa 7 ngày, hết hạn cần đăng nhập lại; quên mật khẩu thì đặt lại bằng mã OTP gửi qua email (hiệu lực 10 phút, nhập sai tối đa 5 lần).'),
])

# ---------- help_articles.json ----------
print('help_articles.json')
NEW = [
 art('quy-tac-dat-lich-va-goi', 'Quy tắc đặt lịch, gói tháng, thanh toán và nhắc lịch',
  'Tài liệu tóm tắt khung giờ đặt, thời gian đặt trước, thời hạn và chiết khấu gói tháng, hạn thanh toán, nhắc lịch và dạng mã đơn.',
  [('Đặt dịch vụ vào khung giờ nào và đặt trước bao lâu', 'Giờ bắt đầu dịch vụ nằm trong khung 08:00 đến 18:00. Bạn có thể đặt cho ngay trong ngày hôm nay nhưng phải đặt trước giờ làm tối thiểu 2 giờ. Dịch vụ một lần cần ngày giờ ở tương lai.'),
   ('Gói tháng có những thời hạn và chiết khấu nào', 'Gói tháng có 4 mức: 1 tháng (4 tuần) chiết khấu 0%, 2 tháng (8 tuần) chiết khấu 5%, 3 tháng (12 tuần) chiết khấu 10%, 6 tháng (24 tuần) chiết khấu 20%. Hệ thống tự sinh các buổi theo ngày trong tuần, giờ bắt đầu và thời lượng mỗi buổi bạn chọn. Kiểm tra giá theo số buổi và Tổng thanh toán ở bước xác nhận.'),
   ('Phương thức thanh toán và thời hạn', 'Có 3 phương thức: Tiền mặt, Ví CleanWise hoặc chuyển khoản qua payOS/VietQR. Đơn nhiều buổi (gói định kỳ) không dùng tiền mặt. Đơn chuyển khoản phải thanh toán trong 30 phút kể từ lúc tạo đơn, quá hạn đơn tự hủy và voucher được trả lại. Mỗi liên kết thanh toán có hiệu lực 5 phút và có thể tạo lại khi đơn còn hiệu lực.'),
   ('Thanh toán tiền mặt được xác nhận thế nào', 'Sau buổi làm, nhân viên xác nhận đã thu tiền. Nếu sau 2 giờ chưa có xác nhận hệ thống nhắc nhở, sau 24 giờ hệ thống tự xử lý khoản đang chờ xác nhận.'),
   ('Nhân viên yêu thích được ưu tiên bao lâu', 'Khi bạn chọn nhân viên yêu thích, nhân viên đó có 1 giờ để nhận việc. Nếu từ chối hoặc hết thời gian ưu tiên, đơn được mở cho các nhân viên khác và bạn được thông báo.'),
   ('Khi nào hệ thống nhắc lịch', 'Hệ thống nhắc lịch cho khách hàng và nhân viên trước giờ làm 60 phút.'),
   ('Mã đơn, mã khiếu nại, mã giao dịch ví có dạng gì', 'Mã đơn bắt đầu bằng CW-, mã khiếu nại bằng KN-, mã giao dịch ví bằng GD-, theo sau là ngày (YYMMDD) và 5 ký tự ngẫu nhiên.')],
  'khung giờ 08:00 18:00 đặt trước 2 giờ gói tháng chiết khấu 5% 10% 20% thanh toán 30 phút liên kết 5 phút tiền mặt nhắc lịch 60 phút mã đơn CW', 'CUSTOMER'),
 art('han-muc-vi-va-otp', 'Hạn mức nạp, rút ví, OTP rút tiền và tài khoản ngân hàng',
  'Tài liệu nêu hạn mức nạp và rút ví, OTP rút tiền, thời gian chờ tài khoản ngân hàng mới và cách xử lý lệnh rút thất bại. Áp dụng cho cả khách hàng và nhân viên.',
  [('Hạn mức nạp tiền vào ví', 'Mỗi lần nạp từ 2.000 đến 20.000.000 đồng. Liên kết nạp tiền có hiệu lực 15 phút và tối đa 5 lệnh nạp đang chờ cùng lúc. Lệnh nạp quá hạn tự hủy; nếu bạn đã chuyển tiền thì số dư được cộng khi hệ thống nhận xác nhận, hãy giữ biên nhận để đối chiếu.'),
   ('Hạn mức rút tiền khỏi ví', 'Mỗi lần rút từ 2.000 đến 2.000.000 đồng, tối đa 5.000.000 đồng mỗi ngày. Riêng nhân viên phải giữ lại tối thiểu 400.000 đồng trong ví làm tiền ký quỹ và không được rút xuống dưới mức này.'),
   ('OTP khi rút tiền', 'Rút tiền cần nhập mã OTP 6 chữ số gửi qua email. Mã có hiệu lực 5 phút, nhập sai tối đa 5 lần và chỉ được gửi lại mã sau 60 giây. Không chia sẻ mã OTP cho bất kỳ ai. OTP rút tiền khác với OTP xác minh tài khoản ngân hàng.'),
   ('Tài khoản ngân hàng mới thêm', 'Tài khoản ngân hàng mới thêm phải chờ 24 giờ mới được dùng để rút tiền, và phải ở trạng thái đã xác minh.'),
   ('Lệnh rút thất bại hoặc chưa rõ kết quả', 'Lệnh rút có các trạng thái Đang xử lý, Thành công và Thất bại. Khi thất bại, tiền được hoàn lại vào ví. Nếu chưa rõ kết quả hoặc quá thời gian, lệnh được đưa vào danh sách đối soát để quản trị viên xử lý. Đang xử lý chưa phải thành công; hãy kiểm tra lịch sử giao dịch trước khi tạo lệnh khác.'),
   ('Đối soát số dư ví', 'Hệ thống đối soát số dư ví của mọi người dùng mỗi ngày 1 lần.')],
  'hạn mức nạp rút ví 2.000 20.000.000 2.000.000 5.000.000 OTP 5 phút 60 giây ký quỹ 400.000 tài khoản ngân hàng 24 giờ', 'CUSTOMER'),
 art('khieu-nai-khach-hang', 'Khiếu nại dịch vụ: thời hạn gửi, xử lý và trạng thái',
  'Tài liệu giải thích khi nào gửi khiếu nại, thời hạn tiếp nhận theo loại vấn đề, thời gian quản trị viên phản hồi và các trạng thái khiếu nại.',
  [('Thời hạn gửi khiếu nại', 'Thời hạn tính riêng cho từng buổi dịch vụ và hiển thị theo loại khiếu nại. Mất, thất lạc tài sản: 5 ngày. Hư hỏng tài sản hoặc vấn đề liên quan nhân viên: 3 ngày, tính từ giờ bắt đầu dự kiến của buổi. Chất lượng dịch vụ: 24 giờ với nệm, rèm, sofa, thảm; 48 giờ với giặt ủi; 7 ngày với vệ sinh máy lạnh, máy giặt, bình nóng lạnh; mặc định 3 ngày với dịch vụ khác, tính từ lúc hoàn thành thực tế của buổi. Thời hạn có thể được điều chỉnh theo cấu hình hệ thống.'),
   ('Thời gian xử lý', 'Quản trị viên phản hồi đầu tiên trong 24 giờ và đưa ra kết luận hoặc phương án trong 72 giờ. Nếu cần, bạn có thể được yêu cầu bổ sung thông tin trong 24 giờ. Sau khi bạn đồng ý phương án, hạn thực hiện phương án là 24 giờ kể từ lúc chấp nhận.'),
   ('Các trạng thái khiếu nại', 'Chờ xử lý (mới tạo), Đang xem xét (quản trị viên đang xem xét), Đã giải quyết và Bị từ chối. Bạn có thể hủy khiếu nại khi chưa được xử lý.'),
   ('Cách gửi và theo dõi', 'Mở đúng đơn hoặc buổi, chọn Phản hồi, chọn loại vấn đề, mô tả và đính kèm ảnh nếu cần. Theo dõi ở Cá nhân, Đánh giá và khiếu nại, tab Khiếu nại. Giữ mã đơn, buổi dịch vụ và nội dung đã gửi để đối chiếu.'),
   ('Muốn hủy đơn nhưng còn dưới 6 giờ', 'Khi còn dưới 6 giờ trước giờ làm bạn không tự hủy được trên ứng dụng. Hãy gửi khiếu nại để quản trị viên xem xét.')],
  'khiếu nại thời hạn 5 ngày 3 ngày 24 giờ 48 giờ 7 ngày phản hồi 72 giờ trạng thái hủy khiếu nại', 'CUSTOMER'),
 art('tai-khoan-va-bao-mat', 'Đăng nhập, phiên đăng nhập và đặt lại mật khẩu',
  'Tài liệu nêu thời hạn phiên đăng nhập và cách đặt lại mật khẩu bằng OTP qua email.',
  [('Phiên đăng nhập kéo dài bao lâu', 'Phiên đăng nhập có hiệu lực tối đa 7 ngày, hết thời hạn bạn cần đăng nhập lại.'),
   ('Quên mật khẩu', 'Chọn đặt lại mật khẩu, nhập mã OTP gửi qua email rồi đặt mật khẩu mới. Mã có hiệu lực 10 phút và được nhập sai tối đa 5 lần. Không chia sẻ mật khẩu hoặc mã OTP.')],
  'đăng nhập phiên 7 ngày quên mật khẩu OTP email 10 phút', 'CUSTOMER'),
 art('diem-tin-nhiem-nhan-vien', 'Điểm tín nhiệm và hạn chế nhận việc của nhân viên',
  'Tài liệu giải thích cách tính điểm tín nhiệm thang 10, các hành vi bị trừ điểm và các mức hạn chế nhận việc.',
  [('Cách tính điểm', 'Điểm tín nhiệm tính trên thang 10. Hệ thống lấy 10 điểm trừ tổng điểm của các vi phạm đã được xác nhận trong 30 ngày gần nhất; thấp nhất là 0. Vi phạm quá 30 ngày hoặc được quản trị viên miễn trừ sẽ không còn bị tính.'),
   ('Các hành vi bị trừ điểm', 'Hủy nhận việc trước giờ bắt đầu ít nhất 6 giờ: trừ 2 điểm, ghi nhận khi bạn xác nhận hủy. Báo vắng khi còn dưới 6 giờ và chưa đến giờ bắt đầu: trừ 3 điểm. Không check-in khiến phân công bị hệ thống tự hủy: trừ 4 điểm. Hai trường hợp sau được trừ khi quản trị viên xác nhận vi phạm.'),
   ('Cảnh báo và hạn chế', 'Điểm còn 6 hoặc 7: hiển thị cảnh báo. Điểm còn 4 hoặc 5 sau khi xác nhận vi phạm: bị hạn chế nhận việc mới 24 giờ. Điểm từ 0 đến 3: hạn chế 72 giờ. Thời hạn tính từ lúc xác nhận vi phạm. Khi điểm về 0, hồ sơ được xem xét và có thể bị tạm khóa 7 ngày hoặc đề xuất cấm nhận việc, đề xuất cần một quản trị viên khác duyệt trong 72 giờ.'),
   ('Khiếu nại về điểm tín nhiệm', 'Nếu bạn cho rằng vi phạm không đúng, gửi khiếu nại kèm giải trình và bằng chứng. Khiếu nại được chấp nhận thì hệ thống miễn vi phạm, tính lại điểm và gỡ biện pháp xử lý nếu không còn đủ căn cứ.')],
  'điểm tín nhiệm thang 10 trừ điểm 2 điểm 3 điểm 4 điểm hạn chế nhận việc 24 giờ 72 giờ khóa 7 ngày', 'WORKER'),
 art('dang-ky-va-duyet-ho-so-nhan-vien', 'Đăng ký và duyệt hồ sơ nhân viên',
  'Tài liệu mô tả các bước đăng ký tài khoản nhân viên, gửi hồ sơ, duyệt hoặc từ chối hồ sơ và đình chỉ.',
  [('Quy trình đăng ký', 'Đăng ký tài khoản và hoàn thiện hồ sơ ở trạng thái nháp, sau đó gửi hồ sơ để chuyển sang chờ duyệt. Quản trị viên kiểm tra thông tin và hình ảnh giấy tờ rồi duyệt hoặc từ chối.'),
   ('Kết quả duyệt', 'Hồ sơ được duyệt chuyển sang hoạt động và bạn được nhận việc. Hồ sơ bị từ chối sẽ kèm lý do và các trường cần chỉnh sửa; bạn cập nhật rồi gửi lại. Hệ thống thông báo ở mỗi bước.'),
   ('Bị đình chỉ', 'Quản trị viên có thể đình chỉ nhân viên, khi đó bạn không được nhận việc.')],
  'đăng ký nhân viên hồ sơ chờ duyệt từ chối đình chỉ giấy tờ', 'WORKER'),
]
patch('help_articles.json', [
 ('Đơn thanh toán online: tiền được ghi nhận sau khi bạn check-out, vào ví sau thời gian giữ (mặc định 24 giờ). Nếu đơn có khiếu nại đang mở thì tiền chưa vào ví cho đến khi khiếu nại được xử lý.',
  'Đơn thanh toán online: thu nhập (sau khi trừ hoa hồng 10%) được cộng vào ví ngay khi buổi làm hoàn thành.'),
 ('Cần check-out trong thời gian cho phép sau giờ kết thúc dự kiến, quá hạn hệ thống sẽ tự hoàn thành buổi.',
  'Phải check-out chậm nhất 30 phút sau giờ kết thúc dự kiến; quá hạn hệ thống xử lý buổi là bỏ lỡ và thông báo cho các bên.'),
 ('Bạn phải ở trong bán kính 300 m quanh địa chỉ làm việc và tín hiệu GPS đủ chính xác.',
  'Bạn phải ở trong bán kính 300 m quanh địa chỉ làm việc, sai số GPS không quá 100 m, và tải ảnh trước khi làm (tối đa 5 ảnh).'),
 ('Với buổi đang mở cho mọi nhân viên, mở buổi đó rồi nhấn Nhận việc.',
  'Với buổi đang mở cho mọi nhân viên, mở buổi đó rồi nhấn Nhận việc. Bạn có thể nhận từng buổi hoặc toàn bộ các buổi của một gói, và chỉ nhận được trước giờ bắt đầu của buổi. Với đơn tiền mặt, ví cần đủ số dư để giữ trước hoa hồng 10%.'),
 ('hạn phản hồi và số phút còn lại.',
  'hạn phản hồi và số phút còn lại. Hạn phản hồi do quản trị viên chọn: 15, 30 hoặc 60 phút (mặc định 15 phút).'),
 ('kèm số phút còn lại để nhận.',
  'kèm số phút còn lại để nhận (cửa sổ ưu tiên là 1 giờ).'),
 ('Mức giữ lại tối thiểu trong ví và hạn mức rút hiển thị ngay trong ứng dụng.',
  'Bạn phải giữ lại tối thiểu 400.000 đồng trong ví làm tiền ký quỹ nên chỉ rút được phần vượt mức này. Mỗi lần rút từ 2.000 đến 2.000.000 đồng, tối đa 5.000.000 đồng mỗi ngày. Cần nhập OTP 6 số gửi qua email (hiệu lực 5 phút, sai tối đa 5 lần, gửi lại sau 60 giây). Tài khoản ngân hàng mới thêm phải chờ 24 giờ mới được dùng để rút. Lệnh rút thất bại được hoàn lại vào ví.'),
 ('Đơn đang thực hiện không thể hủy.',
  'Đơn đang thực hiện hoặc đã hoàn thành không thể hủy. Chỉ hủy được khi đơn ở trạng thái Chờ nhận việc hoặc Đã nhận (buổi ở trạng thái Chờ thực hiện).'),
 ('Đơn chưa thanh toán thì không có khoản hoàn.',
  'Đơn chưa thanh toán thì không có khoản hoàn. Hiện chưa áp dụng phí hủy.'),
 ('Giữ mã đơn và thời điểm thao tác khi cần đối chiếu.',
  'Khi còn dưới 6 giờ trước giờ làm, bạn không tự hủy được trên ứng dụng; hãy gửi khiếu nại để quản trị viên xem xét. Giữ mã đơn và thời điểm thao tác khi cần đối chiếu.'),
 ('Với dịch vụ một lần, chọn ngày và giờ bắt đầu ở tương lai.',
  'Với dịch vụ một lần, chọn ngày và giờ bắt đầu ở tương lai (khung 08:00-18:00, đặt trước tối thiểu 2 giờ).'),
 ('chọn ngày trong tuần, giờ bắt đầu và thời hạn gói theo các lựa chọn hiển thị.',
  'chọn ngày trong tuần, giờ bắt đầu và thời hạn gói theo các lựa chọn hiển thị (gói 1/2/3/6 tháng tương ứng 4/8/12/24 tuần, chiết khấu 0%/5%/10%/20%).'),
 ('Giờ bắt đầu của dịch vụ một lần phải ở tương lai.',
  'Giờ bắt đầu của dịch vụ một lần phải ở tương lai, trong khung 08:00-18:00 và cách hiện tại tối thiểu 2 giờ.'),
 ('Nếu có nhân viên phù hợp trong danh sách, chọn người muốn gửi yêu cầu.',
  'Nếu có nhân viên phù hợp trong danh sách, chọn người muốn gửi yêu cầu. Nhân viên được chọn có 1 giờ để nhận; nếu từ chối hoặc hết thời gian, đơn được mở cho nhân viên khác.'),
 ('Việc chọn nhân viên yêu thích gửi yêu cầu cho người được chọn.',
  'Việc chọn nhân viên yêu thích gửi yêu cầu cho người được chọn, người đó có 1 giờ để nhận; nếu từ chối hoặc hết thời gian, đơn được mở cho các nhân viên khác.'),
], new_articles=NEW, slug_rename=('dat-don-dich-vu', 'dat-don-tom-tat'))

# ---------- kiem tra ----------
print('--- KIEM TRA ---')
seen = {}
for fn in ['customer_app_guide.json','customer_booking_guide.json','customer_payment_guide.json','help_articles.json']:
    for a in load(fn):
        s = a['slug']
        if s in seen: print('TRUNG SLUG:', s, fn, seen[s])
        seen[s] = fn
print('Tong so bai:', len(seen), '| Khong trung slug neu khong co dong TRUNG o tren')